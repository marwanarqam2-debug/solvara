"""Alarm escalation, flood, stale and KPI reports through the CLI."""

from tests.conftest import Runner
from tests.test_alarms import T0, evaluate, raise_alarm, rule_ok
from tests.test_indexation import err, ok


def escalations(run: Runner, at: str, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, text = run("alarm-report", "escalations", "--at", at, *extra)
    assert status in (0, 1), text
    return status, payload["report"]  # type: ignore[index,return-value]


def test_escalation_limits_by_severity(seeded: Runner) -> None:
    rule_ok(seeded)  # critical, 15 minutes
    rule_ok(seeded, "MAJ-01", **{"--severity": "major", "--metric": "power"})
    rule_ok(seeded, "WARN-01", **{"--severity": "warning", "--metric": "voltage"})
    rule_ok(seeded, "INFO-01", **{"--severity": "info", "--metric": "status"})
    for code, rule in (
        ("ALM-C", "TEMP-HI"),
        ("ALM-M", "MAJ-01"),
        ("ALM-W", "WARN-01"),
        ("ALM-I", "INFO-01"),
    ):
        raise_alarm(seeded, code, "70", T0, rule)
    # Exactly at the critical limit is not yet beyond it.
    status, report = escalations(seeded, "2026-01-01T00:15:00Z")
    assert (status, report["count"]) == (0, 0)
    status, report = escalations(seeded, "2026-01-01T00:15:01Z")
    assert status == 1
    assert [item["code"] for item in report["escalations"]] == ["ALM-C"]
    item = report["escalations"][0]
    assert item["age_seconds"] == 901
    assert item["limit_minutes"] == 15
    assert item["newly_escalated"] is True
    assert report["newly_escalated"] == 1
    # Re-running reports it again without stamping a second event.
    status, report = escalations(seeded, "2026-01-01T00:20:00Z")
    assert (status, report["count"], report["newly_escalated"]) == (1, 1, 0)
    kinds = [e["kind"] for e in ok(seeded, "alarm show ALM-C")["alarm"]["events"]]
    assert kinds == ["raised", "escalated"]
    # Major joins after 60 minutes, warning after 240, info never.
    _, report = escalations(seeded, "2026-01-01T01:00:01Z")
    assert [item["code"] for item in report["escalations"]] == ["ALM-C", "ALM-M"]
    _, report = escalations(seeded, "2026-01-02T00:00:00Z")
    assert [item["code"] for item in report["escalations"]] == ["ALM-C", "ALM-M", "ALM-W"]


def test_escalation_excludes_acked_shelved_cleared(seeded: Runner) -> None:
    rule_ok(seeded)
    rule_ok(seeded, "R-02", **{"--metric": "power"})
    rule_ok(seeded, "R-03", **{"--metric": "voltage"})
    rule_ok(seeded, "R-04", **{"--metric": "frequency"})
    raise_alarm(seeded, "ALM-ACK", "70", T0, "TEMP-HI")
    raise_alarm(seeded, "ALM-SHELF", "70", T0, "R-02")
    raise_alarm(seeded, "ALM-CLEAR", "70", T0, "R-03")
    raise_alarm(seeded, "ALM-OPEN", "70", T0, "R-04")
    ok(seeded, "alarm ack ALM-ACK --at 2026-01-01T00:01:00Z")
    ok(
        seeded,
        "alarm shelve ALM-SHELF --at 2026-01-01T00:01:00Z"
        " --until 2026-01-01T05:00:00Z --reason Window",
    )
    ok(seeded, "alarm clear ALM-CLEAR --at 2026-01-01T00:01:00Z --note Fixed")
    status, report = escalations(seeded, "2026-01-01T02:00:00Z", "--site", "SITE-01")
    assert status == 1
    assert [item["code"] for item in report["escalations"]] == ["ALM-OPEN"]
    assert report["site"] == "SITE-01"
    assert err(seeded, "alarm-report escalations --at " + T0 + " --site SITE-99") == (
        "site_not_found"
    )
    # Acking the escalated alarm takes it off the list; the stamp stays.
    ok(seeded, "alarm ack ALM-OPEN --at 2026-01-01T02:05:00Z")
    status, report = escalations(seeded, "2026-01-01T03:00:00Z")
    assert (status, report["count"]) == (0, 0)
    assert ok(seeded, "alarm show ALM-OPEN")["alarm"]["escalated_at"] == "2026-01-01T02:00:00Z"


def test_flood_counts_raises_and_reraises(seeded: Runner) -> None:
    rule_ok(seeded)
    rule_ok(seeded, "R-02", **{"--metric": "power", "--severity": "major"})
    evaluate(seeded, "70", T0)
    evaluate(seeded, "71", "2026-01-01T00:01:00Z")  # re-raise
    evaluate(seeded, "72", "2026-01-01T00:02:00Z")  # re-raise
    raise_alarm(seeded, "ALM-P", "70", "2026-01-01T00:03:00Z", "R-02")
    window = "--site SITE-01 --from " + T0 + " --to 2026-01-01T01:00:00Z"
    status, payload, _ = seeded(*("alarm-report flood " + window + " --threshold 5").split())
    assert status == 0
    report = payload["report"]  # type: ignore[index]
    assert report["raises"] == 4
    assert report["flooding"] is False
    assert report["by_rule"] == [
        {"rule": "TEMP-HI", "raises": 3},
        {"rule": "R-02", "raises": 1},
    ]
    # At the threshold exactly it is flooding, exit 1.
    status, payload, _ = seeded(*("alarm-report flood " + window + " --threshold 4").split())
    assert status == 1
    assert payload["report"]["flooding"] is True  # type: ignore[index]
    # Window is half-open: the 00:03 raise falls outside [00:00, 00:03).
    narrow = ok(
        seeded,
        "alarm-report flood --site SITE-01 --from "
        + T0
        + " --to 2026-01-01T00:03:00Z --threshold 10",
    )["report"]
    assert narrow["raises"] == 3
    assert err(seeded, "alarm-report flood " + window + " --threshold 0") == ("non_positive_value")
    assert (
        err(
            seeded,
            "alarm-report flood --site SITE-01 --from 2026-01-01T01:00:00Z --to " + T0,
        )
        == "bad_period"
    )
    assert (
        err(seeded, "alarm-report flood --site SITE-99 --from " + T0 + " --to 2026-01-01T01:00:00Z")
        == "site_not_found"
    )


def test_stale_alarms_age_boundary(seeded: Runner) -> None:
    rule_ok(seeded)
    rule_ok(seeded, "R-02", **{"--metric": "power"})
    raise_alarm(seeded, "ALM-OLD", "70", T0, "TEMP-HI")
    raise_alarm(seeded, "ALM-NEW", "70", "2026-01-01T12:00:00Z", "R-02")
    # Default minimum age is one day; exactly one day old counts.
    status, payload, _ = seeded(
        "alarm-report", "stale", "--at", "2026-01-02T00:00:00Z", "--site", "SITE-01"
    )
    assert status == 1
    report = payload["report"]  # type: ignore[index]
    assert report["count"] == 1
    assert report["alarms"][0]["code"] == "ALM-OLD"
    assert report["alarms"][0]["age_seconds"] == 86_400
    status, payload, _ = seeded("alarm-report", "stale", "--at", "2026-01-01T23:59:59Z")
    assert (status, payload["report"]["count"]) == (0, 0)  # type: ignore[index]
    # A shorter minimum age catches both, oldest first.
    status, payload, _ = seeded(
        "alarm-report",
        "stale",
        "--at",
        "2026-01-02T00:00:00Z",
        "--min-age-seconds",
        "43200",
    )
    assert [a["code"] for a in payload["report"]["alarms"]] == ["ALM-OLD", "ALM-NEW"]  # type: ignore[index]
    # Cleared alarms are never stale.
    ok(seeded, "alarm clear ALM-OLD --at 2026-01-02T01:00:00Z --note Done")
    status, payload, _ = seeded(
        "alarm-report",
        "stale",
        "--at",
        "2026-01-03T00:00:00Z",
        "--min-age-seconds",
        "43200",
    )
    assert [a["code"] for a in payload["report"]["alarms"]] == ["ALM-NEW"]  # type: ignore[index]
    assert (
        err(seeded, "alarm-report stale --at " + T0 + " --min-age-seconds=-1") == "negative_value"
    )
    assert err(seeded, "alarm-report stale --at " + T0 + " --site SITE-99") == "site_not_found"


def test_kpis_exact_arithmetic(seeded: Runner) -> None:
    rule_ok(seeded)  # TEMP-HI critical
    rule_ok(seeded, "R-02", **{"--metric": "power", "--severity": "major"})
    rule_ok(seeded, "R-03", **{"--metric": "voltage", "--severity": "info"})
    rule_ok(seeded, "R-04", **{"--metric": "frequency", "--severity": "warning"})
    rule_ok(seeded, "R-05", **{"--metric": "soc", "--severity": "warning"})
    # Raised before the window, cleared inside it.
    raise_alarm(seeded, "ALM-W", "70", "2025-12-31T23:00:00Z", "R-04")
    ok(seeded, "alarm clear ALM-W --at 2026-01-01T00:30:00Z --note GridBack")
    raise_alarm(seeded, "ALM-C", "70", T0, "TEMP-HI")
    raise_alarm(seeded, "ALM-C", "71", "2026-01-01T00:05:00Z", "TEMP-HI")  # re-raise
    ok(seeded, "alarm ack ALM-C --at 2026-01-01T00:10:00Z")
    ok(seeded, "alarm clear ALM-C --at 2026-01-01T01:00:00Z --note Cooled")
    raise_alarm(seeded, "ALM-M", "70", T0, "R-02")
    ok(seeded, "alarm ack ALM-M --at 2026-01-01T02:00:00Z")
    ok(seeded, "alarm clear ALM-M --at 2026-01-01T04:00:00Z --note Repaired")
    raise_alarm(seeded, "ALM-I", "70", T0, "R-03")
    ok(seeded, "alarm ack ALM-I --at 2026-01-01T00:30:00Z")
    raise_alarm(seeded, "ALM-S", "70", "2026-01-02T12:00:00Z", "R-05")
    ok(
        seeded,
        "alarm shelve ALM-S --at 2026-01-02T12:05:00Z"
        " --until 2026-01-03T12:00:00Z --reason Window",
    )
    report = ok(
        seeded,
        "alarm-report kpis --site SITE-01 --from " + T0 + " --to 2026-01-03T00:00:00Z",
    )["report"]
    assert report["raised"] == 4
    assert report["cleared"] == 3  # includes ALM-W, raised before the window
    assert report["acked"] == 3
    assert report["open"] == 2
    # MTTA: (600 + 7200 + 1800) / 3; MTTR: (3600 + 14400) / 2.
    assert (report["mtta_total_seconds"], report["mtta_count"]) == (9_600, 3)
    assert report["mtta_seconds"] == 3_200
    assert (report["mttr_total_seconds"], report["mttr_count"]) == (18_000, 2)
    assert report["mttr_seconds"] == 9_000
    # Critical acked inside 15m, major outside 60m, info has no target.
    assert (report["ack_within_target"], report["ack_target_count"]) == (1, 2)
    assert report["ack_within_target_bp"] == 5_000
    assert report["ack_within_target_percent"] == "50.00%"
    assert report["by_severity"] == {
        "info": 1,
        "warning": 1,
        "major": 1,
        "critical": 1,
    }
    assert report["by_status"] == {
        "active": 0,
        "acknowledged": 1,
        "shelved": 1,
        "cleared": 2,
    }
    assert report["top_rules"][0] == {"rule": "TEMP-HI", "raises": 2}
    assert {item["rule"] for item in report["top_rules"]} == {
        "TEMP-HI",
        "R-02",
        "R-03",
        "R-05",
    }
    assert report["stale_active"] == [
        {
            "code": "ALM-I",
            "rule": "R-03",
            "severity": "info",
            "status": "acknowledged",
            "raised_at": T0,
            "age_seconds": 172_800,
        }
    ]


def test_kpis_empty_window_and_errors(seeded: Runner) -> None:
    rule_ok(seeded)
    report = ok(
        seeded,
        "alarm-report kpis --site SITE-01 --from 2025-12-01T00:00:00Z" " --to 2025-12-02T00:00:00Z",
    )["report"]
    assert report["raised"] == 0
    assert report["cleared"] == 0
    assert report["mtta_seconds"] is None
    assert report["mttr_seconds"] is None
    assert report["ack_within_target_bp"] is None
    assert report["ack_within_target_percent"] is None
    assert report["top_rules"] == []
    assert report["stale_active"] == []
    assert (
        err(
            seeded,
            "alarm-report kpis --site SITE-01 --from 2026-01-02T00:00:00Z --to " + T0,
        )
        == "bad_period"
    )
    assert (
        err(
            seeded,
            "alarm-report kpis --site SITE-99 --from " + T0 + " --to 2026-01-02T00:00:00Z",
        )
        == "site_not_found"
    )
    status, _, text = seeded(
        "alarm-report",
        "kpis",
        "--site",
        "SITE-01",
        "--from",
        T0,
        "--to",
        "2026-01-02T00:00:00Z",
        as_json=False,
    )
    assert status == 0 and "raised 0" in text
