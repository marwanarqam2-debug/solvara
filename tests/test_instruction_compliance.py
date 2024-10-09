"""Grid instruction compliance: operator orders vs metered export.

Everything goes through the CLI entry point except seeding rows the
CLI refuses (counter falling without a reset, a binding instruction
with no limit, an empty instruction window) -- the import/direct-edit
route the report must name rather than guess at -- and one direct
query-count check pinning the batched reads.

The seeded SITE-01 is operating with a 1000 kW grid limit; instructions
default to 10:00-12:00 on 2026-06-01 at a 200 kW ceiling, acknowledged,
and the default export meter reads hourly so average power per hour is
the kWh delta. The report window defaults to the whole day.
"""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from solvara import instruction_compliance
from solvara.cli_mutating import MUTATING
from solvara.store import Store
from tests.conftest import Runner

FROM, TO = "2026-06-01", "2026-06-02"
DAY = "2026-06-01"


def report(
    run: Runner, *extra: str, start: str = FROM, end: str = TO, **kw: object
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "instruction",
        "compliance",
        "--from",
        start,
        "--to",
        end,
        *extra,
        **kw,  # type: ignore[arg-type]
    )
    body = payload["instruction_compliance"] if isinstance(payload, dict) else {}
    return status, body if isinstance(body, dict) else {}, text


def issue(
    run: Runner,
    code: str = "INS-01",
    *,
    site: str = "SITE-01",
    kind: str = "curtailment",
    issued: str = f"{DAY}T08:00:00Z",
    starts: str = f"{DAY}T10:00:00Z",
    ends: str = f"{DAY}T12:00:00Z",
    limit_kw: str | None = "200",
    reason: str | None = None,
    ack: bool = True,
) -> None:
    argv = [
        "instruction",
        "issue",
        code,
        "--site",
        site,
        "--kind",
        kind,
        "--issued-at",
        issued,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
    ]
    if limit_kw is not None:
        argv += ["--limit-kw", limit_kw]
    if reason is not None:
        argv += ["--reason", reason]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    if ack:
        status, payload, _ = run("instruction", "ack", code, "--at", f"{DAY}T08:05:00Z")
        assert status == 0, payload


def meter(
    run: Runner,
    code: str = "M-EXP-01",
    *,
    site: str = "SITE-01",
    kind: str = "export",
    multiplier: int | None = None,
) -> None:
    argv = ["meter", "add", code, "--site", site, "--kind", kind]
    if multiplier is not None:
        argv += ["--multiplier", str(multiplier)]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def reading(
    run: Runner,
    at: str,
    kwh: str,
    *,
    code: str = "M-EXP-01",
    quality: str | None = None,
    reset: bool = False,
) -> None:
    argv = ["reading", "add", code, "--at", at, "--cumulative-kwh", kwh]
    if quality is not None:
        argv += ["--quality", quality]
    if reset:
        argv += ["--reset", "--note", "meter replaced"]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def hourly(run: Runner, *deltas_kw: int, code: str = "M-EXP-01", start_hour: int = 9) -> None:
    """Hourly readings from ``start_hour``; each delta is that hour's kW."""
    cumulative = 0
    reading(run, f"{DAY}T{start_hour:02d}:00:00Z", "0", code=code)
    for offset, delta in enumerate(deltas_kw, start=1):
        cumulative += delta
        reading(run, f"{DAY}T{start_hour + offset:02d}:00:00Z", str(cumulative), code=code)


def second_site(run: Runner, code: str = "SITE-02") -> None:
    status, payload, _ = run(
        "site",
        "add",
        code,
        "--name",
        "SouthField",
        "--kind",
        "wind",
        "--grid-limit-kw",
        "500",
    )
    assert status == 0, payload
    assert run("site", "status", code, "commissioning")[0] == 0


def instruction(body: dict, code: str = "INS-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in body["instructions"] if item["instruction"] == code)


def site_row(body: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in body["by_site"] if item["site"] == code)


def test_empty_fleet_is_clean_and_lists_the_site(seeded: Runner) -> None:
    status, body, _ = report(seeded)
    assert status == 0
    assert body["from"] == "2026-06-01T00:00:00Z"
    assert body["to"] == "2026-06-02T00:00:00Z"
    assert body["site"] is None
    assert body["top"] == 10
    assert body["attention_required"] is False
    assert body["partial"] is False
    assert body["data_issues"] == []
    assert body["sites_with_violations"] == []
    assert body["instructions"] == []
    assert body["violations"] == []
    assert body["violation_episodes_total"] == 0
    assert body["by_kind"] == [] and body["by_status"] == []
    row = site_row(body)
    assert row["verdict"] == "no_instructions"
    assert row["status"] == "operating"
    assert row["instruction_count"] == 0
    assert row["compliance_bp"] is None
    assert row["compliance_percent"] == "n/a"
    assert row["peak_average_w"] is None
    assert row["worst_instruction"] is None
    assert row["export_meters"] == []
    rollup = body["rollup"]
    assert rollup["site_count"] == 1
    assert rollup["instruction_count"] == 0
    assert rollup["violation_count"] == 0
    assert rollup["excess_wh"] == 0 and rollup["excess_kwh"] == "0.000"
    assert rollup["compliance_bp"] is None


def test_compliant_at_exactly_the_limit(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 200, 200, 200, 200)  # 09:00-13:00 at exactly 200 kW
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 0
    item = instruction(body)
    assert item["verdict"] == "compliant"
    assert item["site"] == "SITE-01"
    assert item["agreement"] is None
    assert item["kind"] == "curtailment" and item["status"] == "acknowledged"
    assert item["limit_w"] == 200_000
    assert item["window_seconds"] == 7200
    assert item["assessed_seconds"] == 7200
    assert item["unassessed_seconds"] == 0
    assert item["violation_seconds"] == 0 and item["violation_count"] == 0
    assert item["excess_wh"] == 0 and item["excess_kwh"] == "0.000"
    assert item["metered_export_wh"] == 400_000
    assert item["allowed_wh"] == 400_000
    assert item["peak_average_w"] == 200_000
    assert item["headroom_w"] == 0
    assert item["compliance_bp"] == 10_000
    assert item["compliance_percent"] == "100.00%"
    assert item["excess_bp_of_metered"] == 0
    assert item["partial"] is False
    assert item["meters"] == ["M-EXP-01"]
    assert item["concurrent_instructions"] == []
    assert item["tightest_concurrent_limit_w"] is None
    assert item["unanswered"] is False and item["unanswered_started"] is False
    assert item["acknowledge_latency_seconds"] == 300
    assert item["comply_latency_seconds"] is None
    assert item["measured_peak_w"] is None
    assert item["verified_compliant"] is None
    assert item["verification_disagrees"] is None
    row = site_row(body)
    assert row["verdict"] == "compliant"
    assert row["binding_count"] == 1
    assert row["compliance_bp"] == 10_000
    assert body["rollup"]["compliant_instruction_count"] == 1
    assert body["by_kind"] == [
        {
            "kind": "curtailment",
            "instruction_count": 1,
            "violated_count": 0,
            "violation_count": 0,
            "excess_wh": 0,
        }
    ]
    assert body["by_status"][0]["status"] == "acknowledged"


def test_violation_inside_one_long_interval_is_pro_rata(seeded: Runner) -> None:
    # One 09:00-13:00 interval averaging 300 kW; the 10:00-12:00 order
    # at 200 kW is violated for its whole window, 100 kW x 2 h excess.
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T13:00:00Z", "1200")
    issue(seeded, reason="grid congestion")
    status, body, _ = report(seeded)
    assert status == 1
    assert body["attention_required"] is True
    assert body["sites_with_violations"] == ["SITE-01"]
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["reason"] == "grid congestion"
    assert item["violation_seconds"] == 7200
    assert item["violation_count"] == 1
    assert item["excess_wh"] == 200_000 and item["excess_kwh"] == "200.000"
    assert item["metered_export_wh"] == 600_000
    assert item["allowed_wh"] == 400_000
    assert item["peak_average_w"] == 300_000
    assert item["headroom_w"] == -100_000
    assert item["compliance_bp"] == 0
    assert item["excess_bp_of_metered"] == 3333
    assert body["violations"] == [
        {
            "instruction": "INS-01",
            "site": "SITE-01",
            "kind": "curtailment",
            "status": "acknowledged",
            "from": f"{DAY}T10:00:00Z",
            "to": f"{DAY}T12:00:00Z",
            "seconds": 7200,
            "limit_w": 200_000,
            "peak_average_w": 300_000,
            "excess_wh": 200_000,
            "excess_kwh": "200.000",
            "meters": ["M-EXP-01"],
        }
    ]
    row = site_row(body)
    assert row["verdict"] == "violated"
    assert row["excess_wh"] == 200_000
    assert row["attributed_excess_wh"] == 200_000
    assert row["physical_violation_episodes"] == 1
    assert row["physical_violation_seconds"] == 7200
    assert row["worst_instruction"] == "INS-01"
    assert row["metered_during_instructions_wh"] == 600_000
    rollup = body["rollup"]
    assert rollup["violated_instruction_count"] == 1
    assert rollup["violation_count"] == 1
    assert rollup["excess_kwh"] == "200.000"


def test_partial_window_violation_time_weighted_bp(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 100)  # violation only 10:00-11:00
    issue(seeded, ends=f"{DAY}T13:00:00Z")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["assessed_seconds"] == 10_800
    assert item["violation_seconds"] == 3600
    assert item["violation_count"] == 1
    assert item["excess_wh"] == 100_000
    assert item["metered_export_wh"] == 500_000
    assert item["compliance_bp"] == 6667
    assert item["compliance_percent"] == "66.67%"
    assert body["violations"][0]["from"] == f"{DAY}T10:00:00Z"
    assert body["violations"][0]["to"] == f"{DAY}T11:00:00Z"


def test_separated_violations_are_separate_episodes(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 500, 100)
    issue(seeded, ends=f"{DAY}T14:00:00Z")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["violation_count"] == 2
    assert item["violation_seconds"] == 7200
    assert item["excess_wh"] == 400_000  # 100 kWh + 300 kWh
    assert body["violation_episodes_total"] == 2
    # Worst episode first.
    assert [v["excess_wh"] for v in body["violations"]] == [300_000, 100_000]
    assert body["violations"][0]["from"] == f"{DAY}T12:00:00Z"
    assert site_row(body)["physical_violation_episodes"] == 2


def test_adjacent_violating_intervals_merge_into_one_episode(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 400, 100)
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["violation_count"] == 1
    assert item["excess_wh"] == 300_000
    episode = body["violations"][0]
    assert episode["seconds"] == 7200
    assert episode["peak_average_w"] == 400_000
    assert episode["from"] == f"{DAY}T10:00:00Z"
    assert episode["to"] == f"{DAY}T12:00:00Z"


def test_disconnect_zero_ceiling(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 50, 50, 50, 50)
    issue(seeded, kind="disconnect", limit_kw=None)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["limit_w"] == 0
    assert item["verdict"] == "violated"
    assert item["excess_wh"] == item["metered_export_wh"] == 100_000
    assert item["allowed_wh"] == 0
    assert item["excess_bp_of_metered"] == 10_000


def test_disconnect_with_zero_export_is_compliant(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 0, 0, 0, 0)
    issue(seeded, kind="disconnect", limit_kw=None)
    status, body, _ = report(seeded)
    assert status == 0
    item = instruction(body)
    assert item["verdict"] == "compliant"
    assert item["metered_export_wh"] == 0
    assert item["excess_bp_of_metered"] is None
    assert item["peak_average_w"] == 0


def test_limit_change_kind_is_assessed_like_curtailment(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 250, 250, 100)
    issue(seeded, kind="limit_change")
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body)["excess_wh"] == 100_000
    assert body["by_kind"][0]["kind"] == "limit_change"
    assert body["by_kind"][0]["violated_count"] == 1


def test_reconnect_rejected_cancelled_are_counted_not_assessed(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 900, 900, 900, 900)  # far above every ceiling below
    issue(seeded, "INS-RC", kind="reconnect", limit_kw=None)
    issue(seeded, "INS-RJ", ack=False)
    assert seeded("instruction", "reject", "INS-RJ", "--reason", "unsafe")[0] == 0
    issue(seeded, "INS-CX", ack=False)
    assert seeded("instruction", "cancel", "INS-CX")[0] == 0
    status, body, _ = report(seeded)
    assert status == 0  # none of them bind, however high the export
    assert instruction(body, "INS-RC")["verdict"] == "not_applicable"
    assert instruction(body, "INS-RC")["limit_w"] is None
    assert instruction(body, "INS-RJ")["verdict"] == "excluded"
    assert instruction(body, "INS-CX")["verdict"] == "excluded"
    for code in ("INS-RC", "INS-RJ", "INS-CX"):
        item = instruction(body, code)
        assert item["assessed_seconds"] == 0
        assert item["violation_count"] == 0
        assert item["excess_wh"] == 0
        assert item["compliance_bp"] is None
    rollup = body["rollup"]
    assert rollup["instruction_count"] == 3
    assert rollup["binding_count"] == 0
    assert rollup["excluded_count"] == 2
    assert rollup["not_applicable_count"] == 1
    assert site_row(body)["verdict"] == "no_instructions"
    assert {row["status"] for row in body["by_status"]} == {"acknowledged", "rejected", "cancelled"}


def test_unanswered_instruction_still_binds_and_exits_one(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 100, 100, 100)  # export itself is compliant
    issue(seeded, ack=False)
    status, body, _ = report(seeded)
    assert status == 1  # unanswered after its window started
    item = instruction(body)
    assert item["status"] == "issued"
    assert item["verdict"] == "compliant"
    assert item["unanswered"] is True
    assert item["unanswered_started"] is True
    assert item["acknowledge_latency_seconds"] is None
    assert body["rollup"]["unanswered_count"] == 1
    assert body["rollup"]["unanswered_started_count"] == 1
    assert body["rollup"]["violation_count"] == 0


def test_unanswered_and_violated(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded, ack=False)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["unanswered_started"] is True
    assert body["violations"][0]["status"] == "issued"


def _comply_and_verify(run: Runner, peak_kw: str) -> None:
    assert (
        run("instruction", "comply", "INS-01", "--at", f"{DAY}T08:10:00Z", actor="ops.tech")[0] == 0
    )
    assert (
        run(
            "instruction",
            "verify",
            "INS-01",
            "--at",
            f"{DAY}T12:30:00Z",
            "--measured-peak-kw",
            peak_kw,
            actor="ops.lead",
        )[0]
        == 0
    )


def test_verified_compliant_agrees_with_metering(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 150, 150, 100)
    issue(seeded)
    _comply_and_verify(seeded, "190")
    status, body, _ = report(seeded)
    assert status == 0
    item = instruction(body)
    assert item["status"] == "verified"
    assert item["curtailment"] == "INS-01-C"
    assert item["comply_latency_seconds"] == 600
    assert item["measured_peak_w"] == 190_000
    assert item["verified_compliant"] is True
    assert item["verification_disagrees"] is False
    assert body["rollup"]["verification_disagreement_count"] == 0


def test_verification_peak_above_limit_but_metered_compliant_disagrees(
    seeded: Runner,
) -> None:
    # Interval averages held the ceiling, but the verifier's measured
    # peak did not: the disagreement is named and exits 1.
    meter(seeded)
    hourly(seeded, 100, 150, 150, 100)
    issue(seeded)
    _comply_and_verify(seeded, "250")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "compliant"
    assert item["verified_compliant"] is False
    assert item["verification_disagrees"] is True
    assert body["rollup"]["verification_disagreement_count"] == 1
    assert body["rollup"]["violation_count"] == 0


def test_verification_compliant_but_metered_violated_disagrees(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded)
    _comply_and_verify(seeded, "190")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["verified_compliant"] is True
    assert item["verification_disagrees"] is True


def test_complied_status_and_latencies(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 100, 100, 100)
    issue(seeded)
    assert seeded("instruction", "comply", "INS-01", "--at", f"{DAY}T09:00:00Z")[0] == 0
    status, body, _ = report(seeded)
    assert status == 0
    item = instruction(body)
    assert item["status"] == "complied"
    assert item["acknowledge_latency_seconds"] == 300
    assert item["comply_latency_seconds"] == 3600
    assert item["curtailment"] == "INS-01-C"


def test_agreement_is_named_on_the_instruction(seeded: Runner) -> None:
    assert (
        seeded(
            "agreement",
            "add",
            "AGR-01",
            "--site",
            "SITE-01",
            "--operator",
            "GridCo",
            "--export-limit-kw",
            "800",
            "--starts-on",
            "2026-01-01",
            "--ends-on",
            "2027-01-01",
        )[0]
        == 0
    )
    assert seeded("agreement", "status", "AGR-01", "active")[0] == 0
    meter(seeded)
    hourly(seeded, 100, 100, 100, 100)
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 0
    assert instruction(body)["agreement"] == "AGR-01"


def test_overlapping_instructions_physical_vs_attributed(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 100)
    issue(seeded, "INS-01", ends=f"{DAY}T11:00:00Z", limit_kw="200")
    issue(seeded, "INS-02", ends=f"{DAY}T11:00:00Z", limit_kw="100")
    status, body, _ = report(seeded)
    assert status == 1
    first, second = instruction(body, "INS-01"), instruction(body, "INS-02")
    assert first["excess_wh"] == 100_000
    assert second["excess_wh"] == 200_000
    assert first["concurrent_instructions"] == ["INS-02"]
    assert second["concurrent_instructions"] == ["INS-01"]
    assert first["tightest_concurrent_limit_w"] == 100_000
    assert second["tightest_concurrent_limit_w"] == 200_000
    # Each instruction metered the same export; the site did not.
    assert first["metered_export_wh"] == second["metered_export_wh"] == 300_000
    row = site_row(body)
    assert row["excess_wh"] == 200_000  # physical, at the tightest ceiling
    assert row["attributed_excess_wh"] == 300_000
    assert row["violation_count"] == 2
    assert row["physical_violation_episodes"] == 1
    assert row["physical_violation_seconds"] == 3600
    assert row["violation_seconds"] == 7200
    assert row["metered_during_instructions_wh"] == 300_000
    assert row["allowed_wh"] == 100_000
    assert row["worst_instruction"] == "INS-02"
    rollup = body["rollup"]
    assert rollup["excess_wh"] == 200_000
    assert rollup["attributed_excess_wh"] == 300_000
    assert rollup["violated_instruction_count"] == 2


def test_overlapping_one_compliant_one_violated(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 100)
    issue(seeded, "INS-01", ends=f"{DAY}T11:00:00Z", limit_kw="400")
    issue(seeded, "INS-02", ends=f"{DAY}T11:00:00Z", limit_kw="200")
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body, "INS-01")["verdict"] == "compliant"
    assert instruction(body, "INS-02")["verdict"] == "violated"
    row = site_row(body)
    assert row["excess_wh"] == 100_000
    assert row["compliance_bp"] == 5000  # half the instruction-seconds held
    assert row["assessed_instruction_seconds"] == 7200
    assert row["assessed_seconds"] == 3600  # union, counted once


def test_staggered_overlap_segments(seeded: Runner) -> None:
    # INS-01 10-12 @200, INS-02 11-13 @100, export 300 kW throughout:
    # physical excess binds 200 then 100 then 100.
    meter(seeded)
    hourly(seeded, 300, 300, 300, 300, 300)
    issue(seeded, "INS-01")
    issue(seeded, "INS-02", starts=f"{DAY}T11:00:00Z", ends=f"{DAY}T13:00:00Z", limit_kw="100")
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body, "INS-01")["excess_wh"] == 200_000
    assert instruction(body, "INS-02")["excess_wh"] == 400_000
    row = site_row(body)
    assert row["excess_wh"] == 100_000 + 200_000 + 200_000
    assert row["physical_violation_seconds"] == 10_800
    assert row["physical_violation_episodes"] == 1
    assert instruction(body, "INS-01")["violation_count"] == 1


def test_two_export_meters_are_summed(seeded: Runner) -> None:
    # Neither meter alone breaks 200 kW; together they export 300 kW.
    meter(seeded, "M-EXP-01")
    meter(seeded, "M-EXP-02")
    hourly(seeded, 150, 150, 150, 150, code="M-EXP-01")
    hourly(seeded, 150, 150, 150, 150, code="M-EXP-02")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["peak_average_w"] == 300_000
    assert item["excess_wh"] == 200_000
    assert item["meters"] == ["M-EXP-01", "M-EXP-02"]
    assert item["partial"] is False
    assert body["violations"][0]["meters"] == ["M-EXP-01", "M-EXP-02"]
    assert site_row(body)["export_meters"] == ["M-EXP-01", "M-EXP-02"]


def test_silent_second_export_meter_makes_partial(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01")
    meter(seeded, "M-EXP-02")
    hourly(seeded, 100, 100, 100, 100, code="M-EXP-01")
    # M-EXP-02 metered early morning, then went silent: its share of
    # the instruction window is unknown, so the answer is partial.
    reading(seeded, f"{DAY}T00:00:00Z", "0", code="M-EXP-02")
    reading(seeded, f"{DAY}T01:00:00Z", "100", code="M-EXP-02")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "partial"
    assert item["partial"] is True
    assert item["assessed_seconds"] == 7200
    assert item["excess_wh"] == 0
    assert body["partial"] is True
    assert site_row(body)["verdict"] == "partial"
    assert body["rollup"]["partial_instruction_count"] == 1


def test_export_meter_with_no_readings_does_not_make_partial(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01")
    meter(seeded, "M-EXP-02")
    hourly(seeded, 100, 100, 100, 100, code="M-EXP-01")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 0
    assert instruction(body)["partial"] is False
    assert site_row(body)["export_meters"] == ["M-EXP-01"]


def test_no_export_meter_is_unassessed_never_compliant(seeded: Runner) -> None:
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "unassessed"
    assert item["assessed_seconds"] == 0
    assert item["unassessed_seconds"] == 7200
    assert item["compliance_bp"] is None
    assert item["peak_average_w"] is None
    assert item["headroom_w"] is None
    row = site_row(body)
    assert row["verdict"] == "unassessed"
    assert row["unassessed_seconds"] == 7200
    assert body["rollup"]["unassessed_instruction_count"] == 1
    assert body["rollup"]["unassessed_instruction_seconds"] == 7200


def test_readings_only_before_the_instruction_are_unassessed(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T06:00:00Z", "0")
    reading(seeded, f"{DAY}T07:00:00Z", "100")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body)["verdict"] == "unassessed"
    assert instruction(body)["unassessed_seconds"] == 7200


def test_readings_only_after_the_instruction_are_unassessed(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T14:00:00Z", "0")
    reading(seeded, f"{DAY}T15:00:00Z", "100")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body)["verdict"] == "unassessed"


def test_first_reading_mid_window_leaves_earlier_time_unassessed(seeded: Runner) -> None:
    # The first reading has no predecessor, so 10:00-11:00 has no
    # interval; 11:00-12:00 is assessed and compliant.
    meter(seeded)
    reading(seeded, f"{DAY}T11:00:00Z", "500")
    reading(seeded, f"{DAY}T12:00:00Z", "600")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "partial"
    assert item["assessed_seconds"] == 3600
    assert item["unassessed_seconds"] == 3600
    assert item["compliance_bp"] == 10_000
    assert item["metered_export_wh"] == 100_000


def test_partial_coverage_with_violation_is_violated(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T11:00:00Z", "600")  # 300 kW avg until 11:00
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["assessed_seconds"] == 3600
    assert item["unassessed_seconds"] == 3600
    assert item["excess_wh"] == 100_000
    assert item["compliance_bp"] == 0


def test_estimated_reading_makes_partial(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T11:00:00Z", "200", quality="estimated")
    reading(seeded, f"{DAY}T13:00:00Z", "400")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "partial"
    assert item["partial"] is True
    assert item["excess_wh"] == 0


def test_reset_interval_is_partial_and_uses_new_counter(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "900")
    # Reset at 11:00: delta is the new counter (600 kWh over 2 h).
    reading(seeded, f"{DAY}T11:00:00Z", "600", reset=True)
    reading(seeded, f"{DAY}T13:00:00Z", "800")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["partial"] is True
    assert item["verdict"] == "violated"  # 300 kW avg 10:00-11:00
    assert item["excess_wh"] == 100_000
    assert item["metered_export_wh"] == 400_000


def test_meter_multiplier_scales_energy(seeded: Runner) -> None:
    meter(seeded, multiplier=10)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T13:00:00Z", "120")  # x10 = 1200 kWh, 300 kW avg
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body)["excess_wh"] == 200_000
    assert instruction(body)["peak_average_w"] == 300_000


def test_import_and_generation_meters_are_ignored(seeded: Runner) -> None:
    meter(seeded, "M-EXP-01")
    hourly(seeded, 100, 100, 100, 100)
    meter(seeded, "M-IMP-01", kind="import")
    hourly(seeded, 900, 900, 900, 900, code="M-IMP-01")
    assert (
        seeded(
            "meter",
            "add",
            "M-GEN-01",
            "--site",
            "SITE-01",
            "--kind",
            "generation",
            "--asset",
            "PV-01",
        )[0]
        == 0
    )
    hourly(seeded, 900, 900, 900, 900, code="M-GEN-01")
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 0
    assert instruction(body)["metered_export_wh"] == 200_000
    assert site_row(body)["export_meters"] == ["M-EXP-01"]


def test_retired_export_meter_history_still_counts(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert instruction(body)["excess_wh"] == 200_000


def test_interval_boundaries_aligning_with_instruction(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T10:00:00Z", "0")
    reading(seeded, f"{DAY}T12:00:00Z", "600")  # exactly the window, 300 kW
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["assessed_seconds"] == 7200
    assert item["unassessed_seconds"] == 0
    assert item["excess_wh"] == 200_000


def test_reading_exactly_at_report_end_covers_the_close(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, "2026-06-01T22:00:00Z", "0")
    reading(seeded, "2026-06-02T00:00:00Z", "600")  # 300 kW to midnight
    issue(
        seeded,
        issued=f"{DAY}T20:00:00Z",
        starts=f"{DAY}T22:00:00Z",
        ends="2026-06-02T00:00:00Z",
        ack=False,
    )
    assert seeded("instruction", "ack", "INS-01", "--at", f"{DAY}T20:05:00Z")[0] == 0
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["assessed_seconds"] == 7200
    assert item["excess_wh"] == 200_000


def test_sub_watt_hour_excess_rounds_half_up(seeded: Runner) -> None:
    # 1 Wh over a 2 h interval, disconnect for 1 h of it: 0.5 Wh
    # excess rounds half-up to 1 Wh, and the violation still counts.
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T11:00:00Z", "0.001")
    issue(seeded, kind="disconnect", limit_kw=None, ends=f"{DAY}T11:00:00Z")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["excess_wh"] == 1
    assert item["violation_seconds"] == 3600
    assert body["sites_with_violations"] == ["SITE-01"]
    assert site_row(body)["worst_instruction"] == "INS-01"


def test_tiny_excess_rounding_to_zero_still_violates(seeded: Runner) -> None:
    # 1 Wh over 3 h, disconnect for 1 h: a third of a watt-hour
    # rounds to 0 Wh presented, but the verdict is still violated.
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T12:00:00Z", "0.001")
    issue(seeded, kind="disconnect", limit_kw=None, ends=f"{DAY}T11:00:00Z")
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["verdict"] == "violated"
    assert item["excess_wh"] == 0
    assert item["violation_count"] == 1
    assert body["sites_with_violations"] == ["SITE-01"]
    assert site_row(body)["worst_instruction"] == "INS-01"


def test_report_window_clips_instruction(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 300, 300, 300, 300, 300, 300)
    issue(seeded, ends=f"{DAY}T14:00:00Z")
    status, body, _ = report(seeded, start=f"{DAY}T11:00:00Z", end=f"{DAY}T13:00:00Z")
    assert status == 1
    item = instruction(body)
    assert item["starts_at"] == f"{DAY}T10:00:00Z"
    assert item["ends_at"] == f"{DAY}T14:00:00Z"
    assert item["clipped_from"] == f"{DAY}T11:00:00Z"
    assert item["clipped_to"] == f"{DAY}T13:00:00Z"
    assert item["window_seconds"] == 7200
    assert item["excess_wh"] == 200_000  # only the clipped two hours


def test_instruction_outside_window_is_absent(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 300, 300, 300, 300)
    issue(seeded)  # 10:00-12:00 on 2026-06-01
    status, body, _ = report(seeded, start="2026-06-02", end="2026-06-03")
    assert status == 0
    assert body["instructions"] == []
    assert site_row(body)["verdict"] == "no_instructions"


def test_instruction_ending_at_window_start_is_absent(seeded: Runner) -> None:
    issue(
        seeded,
        issued="2026-05-31T08:00:00Z",
        starts="2026-05-31T10:00:00Z",
        ends=f"{DAY}T00:00:00Z",
        ack=False,
    )
    status, body, _ = report(seeded)
    assert status == 0
    assert body["instructions"] == []


def test_instruction_starting_at_window_end_is_absent(seeded: Runner) -> None:
    issue(
        seeded,
        issued=f"{DAY}T08:00:00Z",
        starts="2026-06-02T00:00:00Z",
        ends="2026-06-02T02:00:00Z",
        ack=False,
    )
    status, body, _ = report(seeded)
    assert status == 0
    assert body["instructions"] == []


def test_multi_day_instruction_clipped_each_day(seeded: Runner) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T00:00:00Z", "0")
    reading(seeded, "2026-06-03T00:00:00Z", "14400")  # 300 kW for 48 h
    issue(
        seeded,
        issued="2026-05-31T08:00:00Z",
        starts=f"{DAY}T00:00:00Z",
        ends="2026-06-03T00:00:00Z",
        ack=False,
    )
    assert seeded("instruction", "ack", "INS-01", "--at", "2026-05-31T08:05:00Z")[0] == 0
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["window_seconds"] == 86_400
    assert item["excess_wh"] == 100_000 * 24
    status, body, _ = report(seeded, start="2026-06-01", end="2026-06-03")
    assert status == 1
    assert instruction(body)["excess_wh"] == 100_000 * 48


def test_timestamp_bounds_match_date_bounds(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded)
    _, by_date, _ = report(seeded)
    _, by_stamp, _ = report(seeded, start="2026-06-01T00:00:00Z", end="2026-06-02T00:00:00Z")
    assert by_date == by_stamp


def test_two_sites_rollup_and_sorting(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01")
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded, "INS-01")
    meter(seeded, "M-EXP-02", site="SITE-02")
    hourly(seeded, 100, 500, 500, 100, code="M-EXP-02")
    issue(seeded, "INS-02", site="SITE-02")
    status, body, _ = report(seeded)
    assert status == 1
    assert [row["site"] for row in body["by_site"]] == ["SITE-02", "SITE-01"]
    assert body["sites_with_violations"] == ["SITE-02", "SITE-01"]
    assert site_row(body, "SITE-01")["excess_wh"] == 200_000
    assert site_row(body, "SITE-02")["excess_wh"] == 600_000
    assert site_row(body, "SITE-02")["status"] == "commissioning"
    rollup = body["rollup"]
    assert rollup["site_count"] == 2
    assert rollup["excess_wh"] == 800_000
    assert rollup["violation_count"] == 2
    assert rollup["assessed_instruction_seconds"] == 14_400
    assert rollup["compliance_bp"] == 0
    assert [v["instruction"] for v in body["violations"]] == ["INS-02", "INS-01"]


def test_site_filter_scopes_everything(seeded: Runner) -> None:
    second_site(seeded)
    meter(seeded, "M-EXP-01")
    hourly(seeded, 100, 100, 100, 100)
    issue(seeded, "INS-01")
    meter(seeded, "M-EXP-02", site="SITE-02")
    hourly(seeded, 100, 500, 500, 100, code="M-EXP-02")
    issue(seeded, "INS-02", site="SITE-02")
    status, body, _ = report(seeded, "--site", "SITE-01")
    assert status == 0  # SITE-02's violation is out of scope
    assert body["site"] == "SITE-01"
    assert [row["site"] for row in body["by_site"]] == ["SITE-01"]
    assert [i["instruction"] for i in body["instructions"]] == ["INS-01"]
    assert body["rollup"]["site_count"] == 1
    status, body, _ = report(seeded, "--site", "SITE-02")
    assert status == 1
    assert body["rollup"]["excess_wh"] == 600_000


def test_site_without_instructions_listed_beside_violating_site(
    seeded: Runner,
) -> None:
    second_site(seeded)
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert site_row(body, "SITE-02")["verdict"] == "no_instructions"
    assert body["rollup"]["site_count"] == 2


def test_top_caps_episode_list_only(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 400, 100, 500, 100)
    issue(seeded, ends=f"{DAY}T16:00:00Z")
    status, body, _ = report(seeded, "--top", "2")
    assert status == 1
    assert body["top"] == 2
    assert len(body["violations"]) == 2
    assert body["violation_episodes_total"] == 3
    assert [v["excess_wh"] for v in body["violations"]] == [300_000, 200_000]
    assert body["rollup"]["violation_count"] == 3
    status, body, _ = report(seeded, "--top", "100")
    assert status == 1
    assert len(body["violations"]) == 3


@pytest.mark.parametrize("top", ["0", "101", "-1"])
def test_top_out_of_range(seeded: Runner, top: str) -> None:
    status, payload, _ = seeded(
        "instruction", "compliance", "--from", FROM, "--to", TO, "--top", top
    )
    assert status == 2
    assert payload["error"] == "instruction_compliance_top_out_of_range"  # type: ignore[index]


def test_unknown_site_is_an_error(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "instruction",
        "compliance",
        "--from",
        FROM,
        "--to",
        TO,
        "--site",
        "SITE-99",
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("start", "end"),
    [(TO, FROM), (FROM, FROM), ("2026-06-02", "2026-06-01")],
)
def test_empty_or_reversed_window_is_an_error(seeded: Runner, start: str, end: str) -> None:
    status, payload, _ = seeded("instruction", "compliance", "--from", start, "--to", end)
    assert status == 2
    assert payload["error"] == "bad_period"  # type: ignore[index]


@pytest.mark.parametrize("bad", ["2026-13-01", "not-a-date", "2026/06/01"])
def test_bad_bound_is_an_error(seeded: Runner, bad: str) -> None:
    status, _, _ = seeded("instruction", "compliance", "--from", bad, "--to", TO)
    assert status == 2


def test_text_output_names_attention_and_rows(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded)
    status, _, text = report(seeded, as_json=False)
    assert status == 1
    assert "instruction compliance" in text
    assert "ATTENTION REQUIRED" in text
    assert "SITE-01" in text and "INS-01" in text
    assert "200.000 kWh" in text


def test_text_output_clean_has_no_attention(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 100, 100, 100)
    issue(seeded)
    status, _, text = report(seeded, as_json=False)
    assert status == 0
    assert "ATTENTION REQUIRED" not in text
    assert "0 violations" in text


def test_report_is_read_only_and_repeatable(seeded: Runner) -> None:
    assert ("instruction", "compliance") not in MUTATING
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded)
    _, before, _ = seeded("instruction", "show", "INS-01")
    first = report(seeded)
    second = report(seeded)
    assert first[0] == second[0] == 1
    assert first[1] == second[1]
    _, after, _ = seeded("instruction", "show", "INS-01")
    assert before == after


def test_batched_queries_do_not_grow_with_instructions(seeded: Runner, db_path: Path) -> None:
    second_site(seeded)
    for site, code in (("SITE-01", "M-EXP-01"), ("SITE-02", "M-EXP-02")):
        meter(seeded, code, site=site)
        hourly(seeded, 100, 300, 300, 100, code=code)
        for index in range(4):
            issue(seeded, f"INS-{site[-2:]}-{index}", site=site)
    statements: list[str] = []
    with Store(db_path) as store:
        store.conn.set_trace_callback(statements.append)
        try:
            body = instruction_compliance.instruction_compliance_report(
                store, start_text=FROM, end_text=TO
            )
        finally:
            store.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert body["rollup"]["instruction_count"] == 8
    assert len(selects) <= 5  # sites, instructions, meters, readings (+filter)


def _direct(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA ignore_check_constraints = ON")
        conn.execute(sql, params)


def test_counter_falling_without_reset_is_a_data_issue(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "500")
    reading(seeded, f"{DAY}T13:00:00Z", "900")
    _direct(
        db_path,
        "UPDATE readings SET cumulative_wh = 100000 WHERE at = ?",
        (f"{DAY}T13:00:00Z",),
    )
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 1
    assert body["partial"] is True
    assert any("counter fell" in issue_text for issue_text in body["data_issues"])
    assert instruction(body)["verdict"] == "unassessed"


def test_binding_instruction_without_limit_is_a_data_issue(seeded: Runner, db_path: Path) -> None:
    meter(seeded)
    hourly(seeded, 100, 100, 100, 100)
    issue(seeded)
    _direct(db_path, "UPDATE grid_instructions SET limit_w = NULL")
    status, body, _ = report(seeded)
    assert status == 1
    assert any("has no limit" in text for text in body["data_issues"])
    assert instruction(body)["verdict"] == "excluded"
    assert body["rollup"]["binding_count"] == 0


def test_empty_instruction_window_is_a_data_issue(seeded: Runner, db_path: Path) -> None:
    issue(seeded)
    _direct(
        db_path,
        "UPDATE grid_instructions SET ends_at = starts_at",
    )
    status, body, _ = report(seeded)
    assert status == 1
    assert any("empty when clipped" in text for text in body["data_issues"])
    assert instruction(body)["window_seconds"] == 0


# -- property-style generated scenarios -------------------------------------
#
# Seeded random fleets built entirely through the CLI: random hourly
# export profiles per site, random binding instructions (kinds, limits,
# windows, answered or not) and random report windows. The oracle below
# recomputes each instruction's assessed/violation seconds and excess
# from the generated profile with plain arithmetic, independent of the
# sweep, and the structural invariants (rollup = sum of sites,
# assessed + unassessed = clipped window, verdict/exit consistency)
# must hold for every generated fleet.


def _oracle(
    profile: list[int], starts_hour: int, ends_hour: int, limit_kw: int
) -> tuple[int, int, int]:
    """(assessed, violation_seconds, excess_wh) for one instruction.

    ``profile[h]`` is the average kW during hour ``h`` of the day; the
    meter readings cover 08:00-16:00, so instruction time outside that
    span is unassessed.
    """
    assessed = violation = excess_wh = 0
    for hour in range(starts_hour, ends_hour):
        if not 8 <= hour < 16:
            continue
        assessed += 3600
        if profile[hour] > limit_kw:
            violation += 3600
            excess_wh += (profile[hour] - limit_kw) * 1000
    return assessed, violation, excess_wh


def _generated_fleet(run: Runner, rng: random.Random, sites: int) -> dict[str, dict[str, object]]:
    """Build ``sites`` sites; return the generated truth per instruction."""
    truth: dict[str, dict[str, object]] = {}
    for site_index in range(sites):
        site = "SITE-01" if site_index == 0 else f"SITE-0{site_index + 1}"
        if site_index:
            second_site(run, site)
        profile = [rng.choice([0, 50, 100, 150, 200, 250, 300, 450]) for _ in range(24)]
        code = f"M-EXP-0{site_index + 1}"
        meter(run, code, site=site)
        cumulative = 0
        reading(run, f"{DAY}T08:00:00Z", "0", code=code)
        for hour in range(8, 16):
            cumulative += profile[hour]
            reading(run, f"{DAY}T{hour + 1:02d}:00:00Z", str(cumulative), code=code)
        for index in range(rng.randint(1, 3)):
            starts = rng.randint(7, 13)
            ends = starts + rng.randint(1, 4)
            kind = rng.choice(["curtailment", "limit_change", "disconnect"])
            limit = 0 if kind == "disconnect" else rng.choice([50, 100, 200, 300])
            name = f"INS-{site_index + 1}-{index}"
            issue(
                run,
                name,
                site=site,
                kind=kind,
                issued=f"{DAY}T06:00:00Z",
                starts=f"{DAY}T{starts:02d}:00:00Z",
                ends=f"{DAY}T{ends:02d}:00:00Z",
                limit_kw=None if kind == "disconnect" else str(limit),
                ack=False,
            )
            assert run("instruction", "ack", name, "--at", f"{DAY}T06:05:00Z")[0] == 0
            assessed, violation, excess = _oracle(profile, starts, ends, limit)
            truth[name] = {
                "site": site,
                "assessed": assessed,
                "violation": violation,
                "excess_wh": excess,
                "window": (ends - starts) * 3600,
            }
    return truth


@pytest.mark.parametrize("seed", [11, 23, 37, 41, 53])
def test_generated_fleets_match_oracle_and_invariants(seeded: Runner, seed: int) -> None:
    rng = random.Random(seed)
    truth = _generated_fleet(seeded, rng, sites=rng.randint(1, 3))
    status, body, _ = report(seeded, "--top", "100")
    for name, expected in truth.items():
        item = instruction(body, name)
        assert item["site"] == expected["site"]
        assert item["assessed_seconds"] == expected["assessed"]
        assert item["violation_seconds"] == expected["violation"]
        assert item["excess_wh"] == expected["excess_wh"]
        assert item["assessed_seconds"] + item["unassessed_seconds"] == expected["window"]
        if expected["violation"]:
            assert item["verdict"] == "violated"
            assert item["violation_count"] >= 1
        elif expected["assessed"] == 0:
            assert item["verdict"] == "unassessed"
        elif item["unassessed_seconds"]:
            assert item["verdict"] == "partial"
        else:
            assert item["verdict"] == "compliant"
        if item["assessed_seconds"]:
            assert 0 <= item["compliance_bp"] <= 10_000
    rollup = body["rollup"]
    assert rollup["instruction_count"] == len(truth)
    assert rollup["binding_count"] == len(truth)
    assert rollup["excess_wh"] == sum(r["excess_wh"] for r in body["by_site"])
    assert rollup["attributed_excess_wh"] == sum(
        int(t["excess_wh"])
        for t in truth.values()  # type: ignore[arg-type]
    )
    assert rollup["violation_seconds"] == sum(
        int(t["violation"])
        for t in truth.values()  # type: ignore[arg-type]
    )
    # Physical excess never exceeds the attributed sum, and equals it
    # only when no two violated instructions overlapped at a site.
    assert rollup["excess_wh"] <= rollup["attributed_excess_wh"]
    assert rollup["violation_count"] == body["violation_episodes_total"]
    assert len(body["violations"]) == body["violation_episodes_total"]
    assert sum(v["excess_wh"] for v in body["violations"]) == (rollup["attributed_excess_wh"])
    assert body["sites_with_violations"] == [
        row["site"] for row in body["by_site"] if row["violation_count"]
    ]
    expect_attention = bool(rollup["violation_count"] or rollup["unassessed_seconds"])
    assert body["attention_required"] is expect_attention
    assert status == (1 if expect_attention else 0)
    for row in body["by_site"]:
        mine = [i for i in body["instructions"] if i["site"] == row["site"]]
        assert row["instruction_count"] == len(mine)
        assert row["attributed_excess_wh"] == sum(i["excess_wh"] for i in mine)
        assert row["assessed_instruction_seconds"] == sum(i["assessed_seconds"] for i in mine)


@pytest.mark.parametrize("seed", [7, 19, 29])
def test_generated_site_filter_is_a_subset(seeded: Runner, seed: int) -> None:
    rng = random.Random(seed)
    _generated_fleet(seeded, rng, sites=3)
    _, fleet, _ = report(seeded, "--top", "100")
    for site in ("SITE-01", "SITE-02", "SITE-03"):
        _, scoped, _ = report(seeded, "--site", site, "--top", "100")
        assert [r["site"] for r in scoped["by_site"]] == [site]
        assert scoped["instructions"] == [i for i in fleet["instructions"] if i["site"] == site]
        assert scoped["by_site"][0] == site_row(fleet, site)
        assert scoped["rollup"]["excess_wh"] == site_row(fleet, site)["excess_wh"]
    assert fleet["rollup"]["excess_wh"] == sum(r["excess_wh"] for r in fleet["by_site"])


@pytest.mark.parametrize("limit_kw", [0, 50, 100, 200, 300, 500, 1000])
def test_raising_the_limit_never_raises_excess(seeded: Runner, limit_kw: int) -> None:
    # One fleet per limit would need a fresh database per parameter;
    # instead each parameter is its own test with a fixed profile, and
    # the expected excess is the oracle's closed form.
    meter(seeded)
    hourly(seeded, 100, 300, 500, 200, start_hour=8)
    issue(
        seeded,
        issued=f"{DAY}T06:00:00Z",
        starts=f"{DAY}T09:00:00Z",
        ends=f"{DAY}T12:00:00Z",
        limit_kw=str(limit_kw) if limit_kw else None,
        kind="curtailment" if limit_kw else "disconnect",
        ack=False,
    )
    assert seeded("instruction", "ack", "INS-01", "--at", f"{DAY}T06:05:00Z")[0] == 0
    status, body, _ = report(seeded)
    profile = [0] * 24
    profile[9], profile[10], profile[11] = 300, 500, 200
    _, violation, excess = _oracle(profile, 9, 12, limit_kw)
    item = instruction(body)
    assert item["excess_wh"] == excess
    assert item["violation_seconds"] == violation
    assert status == (1 if violation else 0)


def test_generated_window_split_adds_up(seeded: Runner) -> None:
    # Splitting the report window at noon: excess and assessed seconds
    # of the halves sum to the whole (episodes may split, energy not).
    rng = random.Random(97)
    _generated_fleet(seeded, rng, sites=2)
    _, whole, _ = report(seeded, "--top", "100")
    _, morning, _ = report(seeded, "--top", "100", start=f"{DAY}T00:00:00Z", end=f"{DAY}T12:00:00Z")
    _, afternoon, _ = report(seeded, "--top", "100", start=f"{DAY}T12:00:00Z", end=TO)
    for key in (
        "excess_wh",
        "attributed_excess_wh",
        "assessed_seconds",
        "unassessed_seconds",
        "violation_seconds",
    ):
        assert morning["rollup"][key] + afternoon["rollup"][key] == whole["rollup"][key], key


@pytest.mark.parametrize(
    ("deltas", "limit_kw", "excess_wh", "violation_seconds", "bp"),
    [
        ((100, 100), "200", 0, 0, 10_000),
        ((200, 200), "200", 0, 0, 10_000),
        ((201, 200), "200", 1_000, 3600, 5000),
        ((300, 100), "200", 100_000, 3600, 5000),
        ((300, 300), "200", 200_000, 7200, 0),
        ((1000, 0), "200", 800_000, 3600, 5000),
        ((0, 0), "200", 0, 0, 10_000),
        ((150, 250), "100", 200_000, 7200, 0),
        ((150, 250), "300", 0, 0, 10_000),
        ((333, 333), "111", 444_000, 7200, 0),
    ],
)
def test_profile_limit_matrix(
    seeded: Runner,
    deltas: tuple[int, int],
    limit_kw: str,
    excess_wh: int,
    violation_seconds: int,
    bp: int,
) -> None:
    meter(seeded)
    hourly(seeded, 100, deltas[0], deltas[1], 100)
    issue(seeded, limit_kw=limit_kw)
    status, body, _ = report(seeded)
    item = instruction(body)
    assert item["excess_wh"] == excess_wh
    assert item["violation_seconds"] == violation_seconds
    assert item["compliance_bp"] == bp
    assert item["metered_export_wh"] == sum(deltas) * 1000
    assert item["allowed_wh"] == int(limit_kw) * 2000
    assert item["peak_average_w"] == max(deltas) * 1000
    assert item["headroom_w"] == (int(limit_kw) - max(deltas)) * 1000
    assert status == (1 if violation_seconds else 0)


@pytest.mark.parametrize(
    ("action", "expected_status", "expected_verdict", "expected_exit"),
    [
        ("none", "issued", "violated", 1),
        ("ack", "acknowledged", "violated", 1),
        ("comply", "complied", "violated", 1),
        ("reject", "rejected", "excluded", 0),
        ("cancel", "cancelled", "excluded", 0),
    ],
)
def test_status_matrix(
    seeded: Runner,
    action: str,
    expected_status: str,
    expected_verdict: str,
    expected_exit: int,
) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded, ack=False)
    if action == "ack":
        assert seeded("instruction", "ack", "INS-01", "--at", f"{DAY}T08:05:00Z")[0] == 0
    elif action == "comply":
        assert seeded("instruction", "ack", "INS-01", "--at", f"{DAY}T08:05:00Z")[0] == 0
        assert seeded("instruction", "comply", "INS-01", "--at", f"{DAY}T08:10:00Z")[0] == 0
    elif action == "reject":
        assert seeded("instruction", "reject", "INS-01", "--reason", "cannot")[0] == 0
    elif action == "cancel":
        assert seeded("instruction", "cancel", "INS-01")[0] == 0
    status, body, _ = report(seeded)
    assert status == expected_exit
    item = instruction(body)
    assert item["status"] == expected_status
    assert item["verdict"] == expected_verdict
    assert body["by_status"] == [
        {
            "status": expected_status,
            "instruction_count": 1,
            "violated_count": 1 if expected_verdict == "violated" else 0,
            "violation_count": 1 if expected_verdict == "violated" else 0,
            "excess_wh": 200_000 if expected_verdict == "violated" else 0,
        }
    ]


def test_by_kind_and_status_grouping_exact(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 300, 100)
    issue(seeded, "INS-01", kind="curtailment")
    issue(seeded, "INS-02", kind="limit_change", limit_kw="100")
    issue(seeded, "INS-03", kind="disconnect", limit_kw=None)
    issue(seeded, "INS-04", kind="reconnect", limit_kw=None)
    status, body, _ = report(seeded)
    assert status == 1
    assert body["by_kind"] == [
        {
            "kind": "curtailment",
            "instruction_count": 1,
            "violated_count": 1,
            "violation_count": 1,
            "excess_wh": 200_000,
        },
        {
            "kind": "disconnect",
            "instruction_count": 1,
            "violated_count": 1,
            "violation_count": 1,
            "excess_wh": 600_000,
        },
        {
            "kind": "limit_change",
            "instruction_count": 1,
            "violated_count": 1,
            "violation_count": 1,
            "excess_wh": 400_000,
        },
        {
            "kind": "reconnect",
            "instruction_count": 1,
            "violated_count": 0,
            "violation_count": 0,
            "excess_wh": 0,
        },
    ]
    # Physical excess binds at the disconnect's zero ceiling.
    assert body["rollup"]["excess_wh"] == 600_000
    assert body["rollup"]["attributed_excess_wh"] == 1_200_000
    assert body["rollup"]["physical_violation_episodes"] == 1
    assert body["rollup"]["violation_count"] == 3


def test_instruction_list_ordering(seeded: Runner) -> None:
    second_site(seeded)
    issue(seeded, "INS-B", starts=f"{DAY}T11:00:00Z", ends=f"{DAY}T12:00:00Z")
    issue(seeded, "INS-A", starts=f"{DAY}T11:00:00Z", ends=f"{DAY}T12:00:00Z")
    issue(seeded, "INS-C", starts=f"{DAY}T09:00:00Z", ends=f"{DAY}T10:00:00Z")
    issue(seeded, "INS-D", site="SITE-02")
    _, body, _ = report(seeded)
    assert [i["instruction"] for i in body["instructions"]] == ["INS-C", "INS-A", "INS-B", "INS-D"]


def test_violation_ordering_ties_break_by_start_then_code(seeded: Runner) -> None:
    second_site(seeded)
    for site, code in (("SITE-01", "M-EXP-01"), ("SITE-02", "M-EXP-02")):
        meter(seeded, code, site=site)
        hourly(seeded, 100, 300, 100, 100, code=code)
    issue(seeded, "INS-Z", ends=f"{DAY}T11:00:00Z")
    issue(seeded, "INS-A", site="SITE-02", ends=f"{DAY}T11:00:00Z")
    _, body, _ = report(seeded)
    assert [v["instruction"] for v in body["violations"]] == ["INS-A", "INS-Z"]
    assert all(v["excess_wh"] == 100_000 for v in body["violations"])


@pytest.mark.parametrize(
    ("start", "end", "window_seconds"),
    [
        (f"{DAY}T10:00:00Z", f"{DAY}T12:00:00Z", 7200),
        (f"{DAY}T10:30:00Z", f"{DAY}T12:00:00Z", 5400),
        (f"{DAY}T10:00:00Z", f"{DAY}T11:15:00Z", 4500),
        (f"{DAY}T09:00:00Z", f"{DAY}T13:00:00Z", 7200),
        (f"{DAY}T10:00:00Z", f"{DAY}T10:01:00Z", 60),
    ],
)
def test_report_window_clipping_matrix(
    seeded: Runner, start: str, end: str, window_seconds: int
) -> None:
    meter(seeded)
    hourly(seeded, 300, 300, 300, 300)
    issue(seeded)
    status, body, _ = report(seeded, start=start, end=end)
    assert status == 1
    item = instruction(body)
    assert item["window_seconds"] == window_seconds
    assert item["assessed_seconds"] == window_seconds
    # 100 kW excess throughout: Wh = 100_000 * seconds / 3600.
    assert item["excess_wh"] == round(100_000 * window_seconds / 3600)


def test_fractional_segment_energy_exact(seeded: Runner) -> None:
    # 100 kWh over 3 h = 33.333 kW; a 30 kW ceiling for the middle
    # hour: excess is exactly 10/3 kWh = 3333.33 Wh -> 3333 presented.
    meter(seeded)
    reading(seeded, f"{DAY}T09:00:00Z", "0")
    reading(seeded, f"{DAY}T12:00:00Z", "100")
    issue(
        seeded,
        starts=f"{DAY}T10:00:00Z",
        ends=f"{DAY}T11:00:00Z",
        limit_kw="30",
    )
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["metered_export_wh"] == 33_333
    assert item["allowed_wh"] == 30_000
    assert item["excess_wh"] == 3_333
    assert item["peak_average_w"] == 33_333
    assert item["headroom_w"] == -3_333


def test_compliance_bp_rounding(seeded: Runner) -> None:
    # One violating hour in seven assessed: 6/7 = 8571.42 bp -> 8571.
    meter(seeded)
    hourly(seeded, 300, 100, 100, 100, 100, 100, 100, 100, start_hour=8)
    issue(
        seeded,
        issued=f"{DAY}T06:00:00Z",
        starts=f"{DAY}T08:00:00Z",
        ends=f"{DAY}T15:00:00Z",
        ack=False,
    )
    assert seeded("instruction", "ack", "INS-01", "--at", f"{DAY}T06:05:00Z")[0] == 0
    status, body, _ = report(seeded)
    assert status == 1
    item = instruction(body)
    assert item["assessed_seconds"] == 7 * 3600
    assert item["violation_seconds"] == 3600
    assert item["compliance_bp"] == 8571
    assert item["compliance_percent"] == "85.71%"


def test_headroom_positive_when_compliant(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 120, 180, 100)
    issue(seeded)
    status, body, _ = report(seeded)
    assert status == 0
    item = instruction(body)
    assert item["peak_average_w"] == 180_000
    assert item["headroom_w"] == 20_000
    assert site_row(body)["peak_average_w"] == 180_000


def test_site_filter_with_no_instructions_is_clean(seeded: Runner) -> None:
    second_site(seeded)
    status, body, _ = report(seeded, "--site", "SITE-02")
    assert status == 0
    assert body["by_site"][0]["verdict"] == "no_instructions"
    assert body["rollup"]["site_count"] == 1


def test_top_one_keeps_only_worst_episode(seeded: Runner) -> None:
    meter(seeded)
    hourly(seeded, 100, 300, 100, 600, 100)
    issue(seeded, ends=f"{DAY}T14:00:00Z")
    status, body, _ = report(seeded, "--top", "1")
    assert status == 1
    assert len(body["violations"]) == 1
    assert body["violations"][0]["excess_wh"] == 400_000
    assert body["violation_episodes_total"] == 2
