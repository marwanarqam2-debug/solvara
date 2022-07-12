"""Alarm rules, evaluation and operator handling through the CLI."""

from tests.conftest import Runner, command
from tests.test_indexation import err, ok

T0 = "2026-01-01T00:00:00Z"


def add_rule(run: Runner, code: str = "TEMP-HI", **over: str | None) -> tuple[int, object, str]:
    defaults: dict[str, str | None] = {
        "--site": "SITE-01",
        "--name": "HotPanel",
        "--metric": "temperature",
        "--comparator": "above",
        "--threshold": "60",
        "--severity": "critical",
        "--deadband": "2",
    }
    return command(run, ("alarm-rule", "add"), defaults, code, **over)


def rule_ok(run: Runner, code: str = "TEMP-HI", **over: str | None) -> dict:  # type: ignore[type-arg]
    status, payload, text = add_rule(run, code, **over)
    assert status == 0, text
    return payload["alarm_rule"]  # type: ignore[index,return-value]


def evaluate(run: Runner, value: str, at: str, rule: str = "TEMP-HI", *extra: str) -> dict:  # type: ignore[type-arg]
    argv = ("alarm", "evaluate", "--rule", rule, "--value", value, "--at", at, *extra)
    status, payload, text = run(*argv)
    assert status == 0, text
    return payload["evaluation"]  # type: ignore[index,return-value]


def raise_alarm(
    run: Runner, code: str, value: str = "70", at: str = T0, rule: str = "TEMP-HI", *extra: str
) -> dict:  # type: ignore[type-arg]
    argv = ("alarm", "raise", code, "--rule", rule, "--value", value, "--at", at, *extra)
    status, payload, text = run(*argv)
    assert status == 0, text
    return payload["alarm"]  # type: ignore[index,return-value]


def test_rule_add_show_list_and_filters(seeded: Runner) -> None:
    created = rule_ok(seeded, **{"--asset": "PV-01", "--delay-seconds": "30"})
    assert created["site"] == "SITE-01"
    assert created["asset"] == "PV-01"
    assert created["threshold_milli"] == 60_000
    assert created["threshold"] == "60.000"
    assert created["deadband_milli"] == 2_000
    assert created["delay_seconds"] == 30
    assert created["enabled"] is True
    assert created["status"] == "active"
    assert created["pending_since"] is None
    rule_ok(
        seeded,
        "SOC-LO",
        **{
            "--name": "LowCharge",
            "--metric": "soc",
            "--comparator": "below",
            "--threshold": "20.5",
            "--severity": "warning",
            "--deadband": "0",
        },
    )
    shown = ok(seeded, "alarm-rule show SOC-LO")["alarm_rule"]
    assert shown["threshold_milli"] == 20_500
    assert shown["asset"] is None
    listed = ok(seeded, "alarm-rule list --site SITE-01")["alarm_rules"]
    assert [r["code"] for r in listed] == ["SOC-LO", "TEMP-HI"]
    by_asset = ok(seeded, "alarm-rule list --asset PV-01")["alarm_rules"]
    assert [r["code"] for r in by_asset] == ["TEMP-HI"]
    by_severity = ok(seeded, "alarm-rule list --severity warning --metric soc")["alarm_rules"]
    assert [r["code"] for r in by_severity] == ["SOC-LO"]
    assert ok(seeded, "alarm-rule list --status disabled")["count"] == 0
    status, _, text = seeded("alarm-rule", "list", as_json=False)
    assert status == 0 and "TEMP-HI" in text and "60.000" in text


def test_rule_add_errors(seeded: Runner) -> None:
    rule_ok(seeded)
    assert add_rule(seeded)[1]["error"] == "duplicate_code"  # type: ignore[index]
    assert add_rule(seeded, "bad code")[1]["error"] == "bad_code"  # type: ignore[index]
    missing_site = add_rule(seeded, "R-01", **{"--site": "SITE-99"})
    assert missing_site[0] == 1 and missing_site[1]["error"] == "site_not_found"  # type: ignore[index]
    missing_asset = add_rule(seeded, "R-02", **{"--asset": "PV-99"})
    assert missing_asset[1]["error"] == "asset_not_found"  # type: ignore[index]
    # An asset from another site cannot scope a rule here.
    ok(seeded, "site add SITE-02 --name South --kind solar --grid-limit-kw 100")
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name A2 --rated-kw 100")
    foreign = add_rule(seeded, "R-03", **{"--asset": "PV-02"})
    assert foreign[0] == 2 and foreign[1]["error"] == "asset_site_mismatch"  # type: ignore[index]
    assert add_rule(seeded, "R-04", **{"--deadband": "-1"})[1]["error"] == "negative_value"  # type: ignore[index]
    assert add_rule(seeded, "R-05", **{"--delay-seconds": "-5"})[1]["error"] == "out_of_range"  # type: ignore[index]
    assert add_rule(seeded, "R-06", **{"--delay-seconds": "86401"})[1]["error"] == (  # type: ignore[index]
        "out_of_range"
    )
    assert add_rule(seeded, "R-07", **{"--threshold": "hot"})[1]["error"] == "not_a_number"  # type: ignore[index]
    assert add_rule(seeded, "R-08", **{"--threshold": "1.0001"})[1]["error"] == (  # type: ignore[index]
        "fractional_unit"
    )
    assert err(seeded, "alarm-rule show NOPE-01") == "alarm_rule_not_found"
    # Nothing from the failed adds landed.
    assert ok(seeded, "alarm-rule list")["count"] == 1


def test_rule_lifecycle_transitions(seeded: Runner) -> None:
    rule_ok(seeded)
    assert err(seeded, "alarm-rule enable TEMP-HI") == "already_in_status"
    disabled = ok(seeded, "alarm-rule disable TEMP-HI")["alarm_rule"]
    assert (disabled["status"], disabled["enabled"]) == ("disabled", False)
    assert err(seeded, "alarm-rule disable TEMP-HI") == "already_in_status"
    enabled = ok(seeded, "alarm-rule enable TEMP-HI")["alarm_rule"]
    assert (enabled["status"], enabled["enabled"]) == ("active", True)
    retired = ok(seeded, "alarm-rule retire TEMP-HI")["alarm_rule"]
    assert (retired["status"], retired["enabled"]) == ("retired", False)
    assert err(seeded, "alarm-rule enable TEMP-HI") == "bad_transition"
    assert err(seeded, "alarm-rule disable TEMP-HI") == "bad_transition"
    assert err(seeded, "alarm-rule retire TEMP-HI") == "already_in_status"
    assert err(seeded, "alarm-rule disable NOPE-01") == "alarm_rule_not_found"
    actions = [entry["action"] for entry in ok(seeded, "audit --entity alarm_rule")["audit"]]
    assert actions == [
        "alarm_rule.add",
        "alarm_rule.disable",
        "alarm_rule.enable",
        "alarm_rule.retire",
    ]
