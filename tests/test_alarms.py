"""Alarm rules, evaluation and operator handling through the CLI."""

from tests.conftest import Runner, command, err, ok

T0 = "2026-01-01T00:00:00Z"


_RULE_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--name": "HotPanel",
    "--metric": "temperature",
    "--comparator": "above",
    "--threshold": "60",
    "--severity": "critical",
    "--deadband": "2",
}


def add_rule(run: Runner, code: str = "TEMP-HI", **over: str | None) -> tuple[int, object, str]:
    return command(run, ("alarm-rule", "add"), dict(_RULE_DEFAULTS), code, **over)


def rule_ok(run: Runner, code: str = "TEMP-HI", **over: str | None) -> dict:  # type: ignore[type-arg]
    status, payload, text = add_rule(run, code, **over)
    assert status == 0, text
    return payload["alarm_rule"]  # type: ignore[index,return-value]


def _alarm_call(run: Runner, key: str, argv: tuple[str, ...]) -> dict:  # type: ignore[type-arg]
    status, payload, text = run(*argv)
    assert status == 0, text
    return payload[key]  # type: ignore[index,return-value]


def evaluate(run: Runner, value: str, at: str, rule: str = "TEMP-HI", *extra: str) -> dict:  # type: ignore[type-arg]
    text = f"alarm evaluate --rule {rule} --value {value} --at {at}"
    return _alarm_call(run, "evaluation", (*text.split(), *extra))


def raise_alarm(
    run: Runner, code: str, value: str = "70", at: str = T0, rule: str = "TEMP-HI", *extra: str
) -> dict:  # type: ignore[type-arg]
    argv = ("alarm", "raise", code, "--rule", rule, "--value", value, "--at", at, *extra)
    return _alarm_call(run, "alarm", argv)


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


def test_manual_raise_dedupes_and_tracks_peak(seeded: Runner) -> None:
    rule_ok(seeded, **{"--asset": "PV-01"})
    raised = raise_alarm(seeded, "ALM-HOT", "63.5", T0, "TEMP-HI", "--message", "SmokeSeen")
    assert raised["status"] == "active"
    assert raised["severity"] == "critical"
    assert raised["asset"] == "PV-01"
    assert raised["peak_value_milli"] == 63_500
    assert raised["raise_count"] == 1
    assert raised["deduplicated"] is False
    assert raised["message"] == "SmokeSeen"
    # A second raise against the open alarm re-raises it in place,
    # whatever code the operator typed, and peak follows the worst.
    again = raise_alarm(seeded, "ALM-OTHER", "71.25", "2026-01-01T00:05:00Z")
    assert again["code"] == "ALM-HOT"
    assert again["deduplicated"] is True
    assert again["raise_count"] == 2
    assert again["peak_value"] == "71.250"
    assert again["last_value_milli"] == 71_250
    lower = raise_alarm(seeded, "ALM-HOT", "65", "2026-01-01T00:06:00Z")
    assert lower["raise_count"] == 3
    assert lower["peak_value_milli"] == 71_250
    assert lower["last_value_milli"] == 65_000
    assert ok(seeded, "alarm list --rule TEMP-HI")["count"] == 1
    events = ok(seeded, "alarm show ALM-HOT")["alarm"]["events"]
    assert [event["kind"] for event in events] == ["raised", "re_raised", "re_raised"]


def test_raise_errors(seeded: Runner) -> None:
    rule_ok(seeded, **{"--asset": "PV-01"})
    raise_alarm(seeded, "ALM-HOT")
    # The open alarm's own code re-raises; another rule reusing a
    # taken code conflicts instead of stealing it.
    rule_ok(seeded, "SOC-LO", **{"--metric": "soc", "--comparator": "below", "--threshold": "20"})
    clash = seeded("alarm", "raise", "ALM-HOT", "--rule", "SOC-LO", "--value", "5", "--at", T0)
    assert clash[0] == 1 and clash[1]["error"] == "duplicate_code"  # type: ignore[index]
    ok(seeded, "alarm-rule disable SOC-LO")
    disabled = seeded("alarm", "raise", "ALM-SOC", "--rule", "SOC-LO", "--value", "5", "--at", T0)
    assert disabled[1]["error"] == "rule_not_active"  # type: ignore[index]
    assert err(seeded, "alarm evaluate --rule SOC-LO --value 5 --at " + T0) == "rule_not_active"
    ok(seeded, "alarm-rule retire SOC-LO")
    assert err(seeded, "alarm evaluate --rule SOC-LO --value 5 --at " + T0) == "rule_not_active"
    assert err(seeded, "alarm raise ALM-X --rule NOPE-01 --value 1 --at " + T0) == (
        "alarm_rule_not_found"
    )
    # Asset-scoped rule refuses a different asset; site-wide rule
    # refuses an asset from another site.
    wrong = "alarm raise ALM-Y --rule TEMP-HI --value 70 --at " + T0 + " --asset BAT-01"
    assert err(seeded, wrong) == "asset_rule_mismatch"
    ok(seeded, "site add SITE-02 --name South --kind solar --grid-limit-kw 100")
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name A2 --rated-kw 100")
    rule_ok(seeded, "SITE-WIDE")
    foreign = "alarm evaluate --rule SITE-WIDE --value 70 --at " + T0 + " --asset PV-02"
    assert err(seeded, foreign) == "asset_site_mismatch"
    # A re-raise stamped before the original raise is refused.
    early = "alarm raise ALM-HOT --rule TEMP-HI --value 70 --at 2025-12-31T23:59:00Z"
    assert err(seeded, early) == "out_of_order"


def test_evaluate_deadband_boundaries_above(seeded: Runner) -> None:
    rule_ok(seeded)
    # At threshold+deadband exactly: hold zone, nothing raises.
    held = evaluate(seeded, "62", T0)
    assert (held["outcome"], held["zone"], held["alarm"]) == ("no_change", "hold", None)
    # One milli-unit beyond raises with an auto-generated code.
    raised = evaluate(seeded, "62.001", "2026-01-01T00:01:00Z")
    assert raised["outcome"] == "raised"
    assert raised["alarm"]["code"] == "ALM-0001"
    assert raised["alarm"]["peak_value_milli"] == 62_001
    # Still breaching: re-raise, peak moves, count increments.
    again = evaluate(seeded, "80", "2026-01-01T00:02:00Z")
    assert again["outcome"] == "re_raised"
    assert again["alarm"]["raise_count"] == 2
    assert again["alarm"]["peak_value_milli"] == 80_000
    # Back into the deadband: hysteresis holds the alarm open.
    hold = evaluate(seeded, "61", "2026-01-01T00:03:00Z")
    assert (hold["outcome"], hold["alarm"]["status"]) == ("held", "active")
    assert hold["alarm"]["last_value_milli"] == 80_000
    # At the threshold exactly: auto-clear with an explanatory note.
    cleared = evaluate(seeded, "60", "2026-01-01T00:04:00Z")
    assert cleared["outcome"] == "cleared"
    assert cleared["alarm"]["status"] == "cleared"
    assert cleared["alarm"]["cleared_at"] == "2026-01-01T00:04:00Z"
    assert "auto-cleared" in cleared["alarm"]["clear_note"]
    # A later breach opens a fresh alarm, not the cleared one.
    fresh = evaluate(seeded, "90", "2026-01-01T00:05:00Z")
    assert fresh["alarm"]["code"] == "ALM-0002"
    assert fresh["alarm"]["raise_count"] == 1
    kinds = [event["kind"] for event in ok(seeded, "alarm show ALM-0001")["alarm"]["events"]]
    assert kinds == ["raised", "re_raised", "cleared"]


def test_evaluate_below_comparator_and_named_code(seeded: Runner) -> None:
    rule_ok(
        seeded,
        "SOC-LO",
        **{
            "--metric": "soc",
            "--comparator": "below",
            "--threshold": "20",
            "--severity": "major",
            "--deadband": "1",
        },
    )
    assert evaluate(seeded, "19", T0, "SOC-LO")["outcome"] == "no_change"
    raised = evaluate(seeded, "18.999", "2026-01-01T00:01:00Z", "SOC-LO", "--code", "ALM-SOC")
    assert raised["alarm"]["code"] == "ALM-SOC"
    deeper = evaluate(seeded, "12", "2026-01-01T00:02:00Z", "SOC-LO")
    assert deeper["alarm"]["peak_value_milli"] == 12_000  # peak is the minimum
    assert evaluate(seeded, "19.5", "2026-01-01T00:03:00Z", "SOC-LO")["outcome"] == "held"
    cleared = evaluate(seeded, "20", "2026-01-01T00:04:00Z", "SOC-LO")
    assert cleared["outcome"] == "cleared"
    # Naming a taken code for a fresh raise conflicts.
    clash = seeded(
        "alarm",
        "evaluate",
        "--rule",
        "SOC-LO",
        "--value",
        "10",
        "--at",
        "2026-01-01T00:05:00Z",
        "--code",
        "ALM-SOC",
    )
    assert clash[1]["error"] == "duplicate_code"  # type: ignore[index]
    # Clear-zone reading with nothing open is a quiet no-change.
    quiet = evaluate(seeded, "55", "2026-01-01T00:06:00Z", "SOC-LO")
    assert (quiet["outcome"], quiet["zone"]) == ("no_change", "clear")


def test_evaluate_delay_pending_reset_and_raise(seeded: Runner) -> None:
    rule_ok(seeded, **{"--delay-seconds": "120"})
    first = evaluate(seeded, "70", T0)
    assert first["outcome"] == "pending"
    assert first["pending_since"] == T0
    assert first["delay_remaining_seconds"] == 120
    assert first["alarm"] is None
    assert ok(seeded, "alarm list")["count"] == 0
    midway = evaluate(seeded, "72", "2026-01-01T00:01:00Z")
    assert (midway["outcome"], midway["delay_remaining_seconds"]) == ("pending", 60)
    # A non-breaching reading resets the clock entirely.
    reset = evaluate(seeded, "61", "2026-01-01T00:01:30Z")
    assert reset["outcome"] == "no_change"
    assert reset["pending_since"] is None
    restarted = evaluate(seeded, "70", "2026-01-01T00:02:00Z")
    assert restarted["pending_since"] == "2026-01-01T00:02:00Z"
    # Exactly at pending+delay the breach has persisted long enough.
    raised = evaluate(seeded, "75", "2026-01-01T00:04:00Z")
    assert raised["outcome"] == "raised"
    assert raised["alarm"]["raised_at"] == "2026-01-01T00:04:00Z"
    assert raised["pending_since"] is None
    # Disabling mid-pending drops the clock too.
    evaluate(seeded, "50", "2026-01-01T00:05:00Z")  # auto-clear
    evaluate(seeded, "70", "2026-01-01T00:06:00Z")  # pending again
    ok(seeded, "alarm-rule disable TEMP-HI")
    assert ok(seeded, "alarm-rule show TEMP-HI")["alarm_rule"]["pending_since"] is None


def test_evaluate_delay_out_of_order(seeded: Runner) -> None:
    rule_ok(seeded, **{"--delay-seconds": "60"})
    evaluate(seeded, "70", "2026-01-01T00:10:00Z")
    early = seeded(
        *["alarm", "evaluate", "--rule", "TEMP-HI", "--value", "70", "--at", "2026-01-01T00:09:00Z"]
    )
    assert early[0] == 2 and early[1]["error"] == "out_of_order"  # type: ignore[index]


def test_site_wide_rule_raises_per_asset(seeded: Runner) -> None:
    rule_ok(seeded)
    pv = evaluate(seeded, "70", T0, "TEMP-HI", "--asset", "PV-01")
    bat = evaluate(seeded, "71", T0, "TEMP-HI", "--asset", "BAT-01")
    site = evaluate(seeded, "72", T0)
    codes = {pv["alarm"]["code"], bat["alarm"]["code"], site["alarm"]["code"]}
    assert len(codes) == 3
    assert pv["alarm"]["asset"] == "PV-01"
    assert site["alarm"]["asset"] is None
    # Each dedupes against its own asset key only.
    pv_again = evaluate(seeded, "73", "2026-01-01T00:01:00Z", "TEMP-HI", "--asset", "PV-01")
    assert pv_again["outcome"] == "re_raised"
    assert pv_again["alarm"]["code"] == pv["alarm"]["code"]
    listed = ok(seeded, "alarm list --asset BAT-01")["alarms"]
    assert [a["code"] for a in listed] == [bat["alarm"]["code"]]


def test_ack_shelve_unshelve_clear_lifecycle(seeded: Runner) -> None:
    rule_ok(seeded)
    raise_alarm(seeded, "ALM-HOT", "70", T0)
    acked = ok(seeded, "alarm ack ALM-HOT --at 2026-01-01T00:10:00Z", actor="tech.a")["alarm"]
    assert acked["status"] == "acknowledged"
    assert acked["ack_at"] == "2026-01-01T00:10:00Z"
    assert acked["ack_by"] == "tech.a"
    shelved = ok(
        seeded,
        "alarm shelve ALM-HOT --at 2026-01-01T00:20:00Z"
        " --until 2026-01-01T06:00:00Z --reason PlannedMaintenance",
        actor="tech.b",
    )["alarm"]
    assert shelved["status"] == "shelved"
    assert shelved["shelved_until"] == "2026-01-01T06:00:00Z"
    assert shelved["shelved_by"] == "tech.b"
    assert shelved["shelve_reason"] == "PlannedMaintenance"
    # A clear-zone reading does not auto-clear a shelved alarm.
    held = evaluate(seeded, "40", "2026-01-01T01:00:00Z")
    assert (held["outcome"], held["alarm"]["status"]) == ("held", "shelved")
    # Unshelving returns to acknowledged, since it was acked first.
    back = ok(seeded, "alarm unshelve ALM-HOT --at 2026-01-01T02:00:00Z")["alarm"]
    assert back["status"] == "acknowledged"
    assert back["shelved_until"] is None
    assert back["shelve_reason"] == ""
    cleared = ok(seeded, "alarm clear ALM-HOT --at 2026-01-01T03:00:00Z --note FansReplaced")[
        "alarm"
    ]
    assert cleared["status"] == "cleared"
    assert cleared["cleared_by"] == "ops.lead"
    assert cleared["clear_note"] == "FansReplaced"
    shown = ok(seeded, "alarm show ALM-HOT")["alarm"]
    assert [(e["kind"], e["actor"]) for e in shown["events"]] == [
        ("raised", "ops.lead"),
        ("acknowledged", "tech.a"),
        ("shelved", "tech.b"),
        ("unshelved", "ops.lead"),
        ("cleared", "ops.lead"),
    ]
    status, _, text = seeded("alarm", "show", "ALM-HOT", as_json=False)
    assert status == 0 and "event" in text and "shelved" in text


def test_unshelve_unacked_returns_to_active(seeded: Runner) -> None:
    rule_ok(seeded)
    raise_alarm(seeded, "ALM-HOT")
    ok(
        seeded,
        "alarm shelve ALM-HOT --at 2026-01-01T00:05:00Z"
        " --until 2026-01-01T01:00:00Z --reason KnownIssue",
    )
    back = ok(seeded, "alarm unshelve ALM-HOT --at 2026-01-01T00:30:00Z")["alarm"]
    assert back["status"] == "active"
    assert back["ack_at"] is None
    # Clearing straight from shelved is allowed too.
    ok(
        seeded,
        "alarm shelve ALM-HOT --at 2026-01-01T00:40:00Z"
        " --until 2026-01-01T02:00:00Z --reason StillKnown",
    )
    cleared = ok(seeded, "alarm clear ALM-HOT --at 2026-01-01T00:50:00Z --note FixedAnyway")[
        "alarm"
    ]
    assert cleared["status"] == "cleared"
    assert cleared["shelve_reason"] == "StillKnown"


def test_operator_transition_errors(seeded: Runner) -> None:
    rule_ok(seeded)
    raise_alarm(seeded, "ALM-HOT", "70", "2026-01-01T01:00:00Z")
    assert err(seeded, "alarm ack NOPE-01") == "alarm_not_found"
    assert err(seeded, "alarm ack ALM-HOT --at 2026-01-01T00:59:00Z") == "out_of_order"
    assert err(seeded, "alarm unshelve ALM-HOT --at 2026-01-01T01:05:00Z") == "bad_transition"
    # Shelve needs a future until and a non-blank reason.
    past = seeded(
        *["alarm", "shelve", "ALM-HOT", "--at", "2026-01-01T01:05:00Z"],
        "--until",
        "2026-01-01T01:05:00Z",
        "--reason",
        "X",
    )
    assert past[0] == 2 and past[1]["error"] == "bad_period"  # type: ignore[index]
    blank = seeded(
        "alarm",
        "shelve",
        "ALM-HOT",
        "--at",
        "2026-01-01T01:05:00Z",
        "--until",
        "2026-01-01T02:00:00Z",
        "--reason",
        " ",
    )
    assert blank[1]["error"] == "note_required"  # type: ignore[index]
    ok(seeded, "alarm ack ALM-HOT --at 2026-01-01T01:10:00Z")
    assert err(seeded, "alarm ack ALM-HOT --at 2026-01-01T01:11:00Z") == "already_in_status"
    ok(
        seeded,
        "alarm shelve ALM-HOT --at 2026-01-01T01:20:00Z"
        " --until 2026-01-01T03:00:00Z --reason Window",
    )
    assert err(seeded, "alarm ack ALM-HOT --at 2026-01-01T01:21:00Z") == "bad_transition"
    reshelve = seeded(
        "alarm",
        "shelve",
        "ALM-HOT",
        "--at",
        "2026-01-01T01:22:00Z",
        "--until",
        "2026-01-01T04:00:00Z",
        "--reason",
        "Again",
    )
    assert reshelve[1]["error"] == "already_in_status"  # type: ignore[index]
    blank_note = seeded("alarm", "clear", "ALM-HOT", "--at", "2026-01-01T01:30:00Z", "--note", " ")
    assert blank_note[1]["error"] == "note_required"  # type: ignore[index]
    ok(seeded, "alarm clear ALM-HOT --at 2026-01-01T01:40:00Z --note Done")
    assert err(seeded, "alarm clear ALM-HOT --at 2026-01-01T01:41:00Z --note Again") == (
        "already_in_status"
    )
    assert err(seeded, "alarm ack ALM-HOT --at 2026-01-01T01:42:00Z") == "bad_transition"
    assert err(seeded, "alarm unshelve ALM-HOT --at 2026-01-01T01:43:00Z") == "bad_transition"
    cleared_shelve = seeded(
        "alarm",
        "shelve",
        "ALM-HOT",
        "--at",
        "2026-01-01T01:44:00Z",
        "--until",
        "2026-01-01T02:00:00Z",
        "--reason",
        "Late",
    )
    assert cleared_shelve[1]["error"] == "bad_transition"  # type: ignore[index]


def test_alarm_list_filters_and_default_timestamps(seeded: Runner) -> None:
    rule_ok(seeded)
    rule_ok(
        seeded,
        "SOC-LO",
        **{"--metric": "soc", "--comparator": "below", "--threshold": "20", "--severity": "info"},
    )
    raise_alarm(seeded, "ALM-HOT", "70", T0)
    raise_alarm(seeded, "ALM-SOC", "10", T0, "SOC-LO")
    ok(seeded, "alarm ack ALM-SOC --at 2026-01-01T00:05:00Z")
    by_status = ok(seeded, "alarm list --status acknowledged")["alarms"]
    assert [a["code"] for a in by_status] == ["ALM-SOC"]
    by_severity = ok(seeded, "alarm list --severity info --site SITE-01")["alarms"]
    assert [a["code"] for a in by_severity] == ["ALM-SOC"]
    assert ok(seeded, "alarm list --status cleared")["count"] == 0
    # --at is optional on operator moves; it defaults to now.
    acked = ok(seeded, "alarm ack ALM-HOT")["alarm"]
    assert acked["status"] == "acknowledged"
    assert acked["ack_at"] is not None
    status, _, text = seeded("alarm", "list", as_json=False)
    assert status == 0 and "ALM-HOT" in text and "ALM-SOC" in text


def test_alarm_mutations_require_authorized_actor(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    rule_ok(seeded)
    raise_alarm(seeded, "ALM-HOT", "70", T0)
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    ok(seeded, "user add OP1 --name Ola --role operator", actor="ADMIN1")
    # Hyphenated groups resolve through command_path into MUTATING,
    # so a viewer is refused on every alarm mutation, reports that
    # stamp escalations included.
    for argv in (
        "alarm-rule add R-99 --site SITE-01 --name X --metric power"
        " --comparator above --threshold 1 --severity info",
        "alarm-rule disable TEMP-HI",
        "alarm evaluate --rule TEMP-HI --value 70 --at " + T0,
        "alarm ack ALM-HOT --at 2026-01-01T00:05:00Z",
        "alarm-report escalations --at 2026-01-01T01:00:00Z",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    # Reads stay open to the viewer.
    assert seeded("alarm", "list", actor="VIEWER1")[0] == 0
    assert seeded("alarm-rule", "show", "TEMP-HI", actor="VIEWER1")[0] == 0
    kpis = "alarm-report kpis --site SITE-01 --from " + T0 + " --to 2026-01-02T00:00:00Z"
    assert seeded(*kpis.split(), actor="VIEWER1")[0] == 0
    # The pre-user bootstrap actor is unknown once users exist.
    status, payload, _ = seeded("alarm", "ack", "ALM-HOT")
    assert (status, payload["error"]) == (1, "unknown_actor")  # type: ignore[index]
    # An operator can work the alarm.
    acked = ok(seeded, "alarm ack ALM-HOT --at 2026-01-01T00:06:00Z", actor="OP1")["alarm"]
    assert acked["ack_by"] == "OP1"
    leaves = leaf_commands(build_parser())
    for leaf in (
        "alarm-rule add",
        "alarm-rule list",
        "alarm-rule show",
        "alarm-rule disable",
        "alarm-rule enable",
        "alarm-rule retire",
        "alarm raise",
        "alarm list",
        "alarm show",
        "alarm ack",
        "alarm shelve",
        "alarm unshelve",
        "alarm clear",
        "alarm evaluate",
        "alarm-report kpis",
        "alarm-report escalations",
        "alarm-report flood",
        "alarm-report stale",
    ):
        assert leaf in leaves, leaf
    for leaf in ("alarm list", "alarm show", "alarm-report kpis", "alarm-report flood"):
        assert leaf not in MUTATING, leaf


def test_alarm_text_output(seeded: Runner) -> None:
    rule_ok(seeded, **{"--delay-seconds": "60"})
    pending = f"alarm evaluate --rule TEMP-HI --value 70 --at {T0}"
    status, _, text = seeded(*pending.split(), as_json=False)
    assert status == 0 and "pending" in text and "60s of delay" in text
    raised = "alarm evaluate --rule TEMP-HI --value 70 --at 2026-01-01T00:01:00Z"
    status, _, text = seeded(*raised.split(), as_json=False)
    assert status == 0 and "raised" in text and "ALM-0001" in text
    status, _, text = seeded(
        "alarm-report", "escalations", "--at", "2026-01-01T01:00:00Z", as_json=False
    )
    assert status == 1 and "newly escalated" in text
    status, _, text = seeded(
        "alarm-report",
        "flood",
        "--site",
        "SITE-01",
        "--from",
        T0,
        "--to",
        "2026-01-01T02:00:00Z",
        "--threshold",
        "1",
        as_json=False,
    )
    assert status == 1 and "FLOODING" in text
    status, _, text = seeded("alarm-report", "stale", "--at", "2026-01-03T00:00:00Z", as_json=False)
    assert status == 1 and "ALM-0001" in text
    status, _, text = seeded("alarm-report", "escalations", "--at", T0, as_json=False)
    assert status == 0 and "no escalated alarms" in text


def test_auto_code_skips_taken_numbers_and_order_guards(seeded: Runner) -> None:
    rule_ok(seeded)
    rule_ok(seeded, "R-02", **{"--metric": "power", "--severity": "major"})
    # ALM-0002 taken by hand, so the auto-generator steps over it.
    raise_alarm(seeded, "ALM-0002", "70", "2026-01-01T01:00:00Z", "R-02")
    raised = evaluate(seeded, "70", "2026-01-01T01:00:00Z")
    assert raised["alarm"]["code"] == "ALM-0003"
    # An auto-clear stamped before the raise is refused, alarm stays open.
    early = "alarm evaluate --rule TEMP-HI --value 40 --at 2026-01-01T00:30:00Z"
    assert err(seeded, early) == "out_of_order"
    assert ok(seeded, "alarm show ALM-0003")["alarm"]["status"] == "active"
    ok(
        seeded,
        "alarm shelve ALM-0003 --at 2026-01-01T01:10:00Z"
        " --until 2026-01-01T03:00:00Z --reason Window",
    )
    assert err(seeded, "alarm unshelve ALM-0003 --at 2026-01-01T00:45:00Z") == "out_of_order"
    # Negative report answers render as text too.
    status, _, text = seeded("alarm-report", "stale", "--at", "2026-01-01T02:00:00Z", as_json=False)
    assert status == 0 and "no stale alarms" in text
    flood = (
        "alarm-report flood --site SITE-01 --from "
        + T0
        + " --to 2026-01-01T02:00:00Z --threshold 10"
    )
    status, _, text = seeded(*flood.split(), as_json=False)
    assert status == 0 and "not flooding" in text
