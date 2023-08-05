"""Noise receptors, limits, readings, exceedances and mitigations."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, entity_factory, err, err_status, ok, report_payload

add_receptor = entity_factory(
    ("receptor", "add"),
    {
        "--site": "SITE-01",
        "--turbine": "T-01",
        "--kind": "dwelling",
        "--name": "Cottage",
        "--distance-m": "620",
        "--bearing-deg": "45.0",
    },
    "receptor",
    "REC-01",
)
add_limit = entity_factory(
    ("noise", "limit-add"),
    {
        "--receptor": "REC-01",
        "--period": "night",
        "--limit-dba": "43.0",
        "--effective-from": "2026-01-01",
        "--background-dba": "35.0",
        "--tonal-penalty-dba": "2.0",
    },
    "noise_limit",
    "LIM-01",
)
add_reading = entity_factory(
    ("noise", "reading-add"),
    {
        "--receptor": "REC-01",
        "--measured-at": "2026-03-01T23:30:00Z",
        "--measured-dba": "42.5",
        "--modelled-dba": "41.0",
    },
    "noise_reading",
    "RD-01",
)
add_mitigation = entity_factory(
    ("mitigation", "add"),
    {
        "--receptor": "REC-01",
        "--action-type": "night_shutdown",
        "--description": "StopTurbineAtNight",
        "--planned-on": "2026-03-05",
        "--due-on": "2026-03-20",
        "--reading": "RD-01",
    },
    "mitigation",
    "MIT-01",
)

_NOISE_TABLES = {
    "noise_receptors",
    "noise_limits",
    "noise_readings",
    "flicker_calendars",
    "flicker_events",
    "flicker_curtailments",
    "noise_complaints",
    "mitigation_actions",
}


def wind_site(run: Runner) -> Runner:
    """Seeded hybrid site plus one wind turbine T-01."""
    assert (
        run(
            "asset",
            "add",
            "T-01",
            "--site",
            "SITE-01",
            "--kind",
            "wind_turbine",
            "--name",
            "Turbine1",
            "--rated-kw",
            "3000",
        )[0]
        == 0
    )
    return run


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def active_limit(run: Runner, code: str = "LIM-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_limit(run, code, **over)
    return ok(run, f"noise limit-status {code} active --on 2026-01-02", actor="env.lead")[
        "noise_limit"
    ]


def validated_reading(run: Runner, code: str = "RD-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_reading(run, code, **over)
    return ok(run, f"noise reading-status {code} validated --on 2026-03-10", actor="env.lead")[
        "noise_reading"
    ]


def test_receptor_add_show_list_and_derived_fields(seeded: Runner) -> None:
    run = wind_site(seeded)
    receptor = add_receptor(run)
    assert receptor["site"] == "SITE-01" and receptor["turbine"] == "T-01"
    assert receptor["bearing_tenths"] == 450 and receptor["bearing_deg"] == "45.0"
    assert receptor["compass"] == "NE" and receptor["distance_band"] == "medium"
    assert receptor["households"] == 1 and receptor["status"] == "active"
    assert receptor["open_exceedances"] == 0 and receptor["reading_count"] == 0
    add_receptor(
        run,
        "REC-02",
        **{
            "--distance-m": "300",
            "--bearing-deg": "180.0",
            "--kind": "school",
            "--households": "4",
        },
    )
    listed = ok(run, "receptor list --site SITE-01")["receptors"]
    assert [r["code"] for r in listed] == ["REC-02", "REC-01"]  # nearest first
    assert listed[0]["compass"] == "S" and listed[0]["distance_band"] == "near"
    assert ok(run, "receptor list --kind school")["count"] == 1
    assert ok(run, "receptor list --turbine T-01")["count"] == 2
    assert show(run, "receptor show REC-01", "receptor")["name"] == "Cottage"


def test_receptor_validation_and_rollback(seeded: Runner) -> None:
    run = wind_site(seeded)
    cases = [
        ("--turbine PV-01", "not_a_turbine"),
        ("--distance-m 0", "distance_out_of_range"),
        ("--distance-m 200001", "distance_out_of_range"),
        ("--bearing-deg 360.0", "bearing_out_of_range"),
        ("--bearing-deg -1.0", "bearing_out_of_range"),
        ("--bearing-deg 45.05", "fractional_unit"),
        ("--households 0", "households_out_of_range"),
    ]
    for flags, code in cases:
        status, error = err_status(
            run,
            f"receptor add REC-01 --site SITE-01 --turbine T-01 --kind dwelling"
            f" --name Cottage --distance-m 620 --bearing-deg 45.0 {flags}"
            if "--turbine" not in flags
            and "--distance" not in flags
            and "--bearing" not in flags
            and "--households" not in flags
            else _receptor_cmd(flags),
        )
        assert error == code, flags
        assert status == 2, flags
    assert ok(run, "receptor list")["count"] == 0  # nothing landed
    assert err(run, "receptor show REC-99") == "noise_receptor_not_found"
    add_receptor(run)
    assert err_status(
        run,
        "receptor add REC-01 --site SITE-01 --turbine T-01"
        " --kind dwelling --name Other --distance-m 100"
        " --bearing-deg 0.0",
    ) == (1, "duplicate_code")


def _receptor_cmd(flags: str) -> str:
    base = {
        "--turbine": "T-01",
        "--distance-m": "620",
        "--bearing-deg": "45.0",
        "--households": "1",
    }
    parts = flags.split()
    base[parts[0]] = parts[1]
    return (
        "receptor add REC-01 --site SITE-01 --kind dwelling --name Cottage"
        f" --turbine {base['--turbine']} --distance-m {base['--distance-m']}"
        f" --bearing-deg {base['--bearing-deg']} --households {base['--households']}"
    )


def test_receptor_wrong_site_turbine(seeded: Runner) -> None:
    run = wind_site(seeded)
    ok(run, "site add SITE-02 --name South --kind wind --grid-limit-kw 500")
    assert (
        err(
            run,
            "receptor add REC-01 --site SITE-02 --turbine T-01"
            " --kind dwelling --name Cottage --distance-m 620"
            " --bearing-deg 45.0",
        )
        == "asset_site_mismatch"
    )


def test_limit_lifecycle_second_person_and_overlap(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    limit = add_limit(run)
    assert limit["status"] == "draft" and limit["limit_dba"] == "43.0"
    assert limit["headroom_tenths"] == 80 and limit["headroom_dba"] == "8.0"
    assert err_status(run, "noise limit-status LIM-01 active --on 2026-01-02") == (
        1,
        "segregation_of_duties",
    )
    active = ok(run, "noise limit-status LIM-01 active --on 2026-01-02", actor="env.lead")[
        "noise_limit"
    ]
    assert active["approved_by"] == "env.lead" and active["approved_on"] == "2026-01-02"
    # Overlapping replacement cannot activate until the old is superseded.
    add_limit(run, "LIM-02", **{"--limit-dba": "42.0", "--effective-from": "2026-06-01"})
    assert (
        err(run, "noise limit-status LIM-02 active --on 2026-05-01", actor="env.lead")
        == "limit_overlap"
    )
    ok(run, "noise limit-status LIM-01 superseded")
    ok(run, "noise limit-status LIM-02 active --on 2026-05-01", actor="env.lead")
    assert ok(run, "noise limit-list --status active")["count"] == 1
    assert err(run, "noise limit-status LIM-02 draft", actor="env.lead") == "bad_transition"
    assert err(run, "noise limit-status LIM-02 active", actor="env.lead") == "already_in_status"


def test_limit_validation_and_expiry(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    assert (
        err(
            run,
            "noise limit-add LIM-01 --receptor REC-01 --period night"
            " --limit-dba 43.0 --background-dba 44.0"
            " --effective-from 2026-01-01",
        )
        == "background_above_limit"
    )
    assert (
        err(
            run,
            "noise limit-add LIM-01 --receptor REC-01 --period night"
            " --limit-dba 19.9 --effective-from 2026-01-01",
        )
        == "level_out_of_range"
    )
    assert (
        err(
            run,
            "noise limit-add LIM-01 --receptor REC-01 --period night"
            " --limit-dba 43.05 --effective-from 2026-01-01",
        )
        == "fractional_unit"
    )
    assert (
        err(
            run,
            "noise limit-add LIM-01 --receptor REC-01 --period night"
            " --limit-dba 43.0 --effective-from 2026-06-01"
            " --effective-to 2026-06-01",
        )
        == "bad_period"
    )
    assert (
        err(
            run,
            "noise limit-add LIM-01 --receptor REC-01 --period night"
            " --limit-dba 43.0 --tonal-penalty-dba 10.1"
            " --effective-from 2026-01-01",
        )
        == "level_out_of_range"
    )
    assert ok(run, "noise limit-list")["count"] == 0
    active_limit(run, **{"--effective-to": "2026-12-31"})
    assert err(run, "noise limit-status LIM-01 expired --on 2026-06-01") == "not_ended"
    expired = ok(run, "noise limit-status LIM-01 expired --on 2027-01-01")["noise_limit"]
    assert expired["status"] == "expired"


def test_reading_requires_active_limit_and_snapshots_it(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    assert err_status(
        run,
        "noise reading-add RD-01 --receptor REC-01"
        " --measured-at 2026-03-01T23:30:00Z --measured-dba 42.5",
    ) == (1, "no_active_limit")
    add_limit(run)  # draft is not enough
    assert (
        err(
            run,
            "noise reading-add RD-01 --receptor REC-01"
            " --measured-at 2026-03-01T23:30:00Z --measured-dba 42.5",
        )
        == "no_active_limit"
    )
    ok(run, "noise limit-status LIM-01 active --on 2026-01-02", actor="env.lead")
    reading = add_reading(run)
    assert reading["period"] == "night" and reading["limit"] == "LIM-01"
    assert reading["assessed_dba"] == "44.5" and reading["margin_tenths"] == 15
    assert reading["is_exceedance"] is True and reading["exceedance_status"] == "open"
    assert reading["basis"] == "measured" and reading["model_bias_dba"] == "1.5"
    # Superseding the limit does not rewrite the snapshot.
    ok(run, "noise limit-status LIM-01 superseded")
    assert show(run, "noise reading-show RD-01", "noise_reading")["limit_dba"] == "43.0"


def test_reading_periods_basis_and_compliant(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    for code, period in (("LIM-D", "day"), ("LIM-E", "evening"), ("LIM-N", "night")):
        active_limit(run, code, **{"--period": period, "--tonal-penalty-dba": "0"})
    day = add_reading(
        run,
        "RD-D",
        **{"--measured-at": "2026-03-01T07:00:00Z", "--measured-dba": "40.0", "--modelled-dba": ""},
    )
    assert day["period"] == "day" and day["exceedance_status"] == "compliant"
    evening = add_reading(
        run,
        "RD-E",
        **{"--measured-at": "2026-03-01T19:00:00Z", "--measured-dba": "", "--modelled-dba": "44.0"},
    )
    assert evening["period"] == "evening" and evening["basis"] == "modelled"
    assert evening["is_exceedance"] is True and evening["model_bias_tenths"] is None
    night = add_reading(
        run,
        "RD-N",
        **{"--measured-at": "2026-03-02T06:59:00Z", "--measured-dba": "43.0", "--modelled-dba": ""},
    )
    assert night["period"] == "night" and night["margin_tenths"] == 0
    assert night["exceedance_status"] == "compliant"  # at the limit is compliant
    assert ok(run, "noise reading-list --period night")["count"] == 1
    assert ok(run, "noise reading-list --exceedance-status open")["count"] == 1


def test_reading_validation_duplicate_and_invalidation(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    assert (
        err(run, "noise reading-add RD-01 --receptor REC-01" " --measured-at 2026-03-01T23:30:00Z")
        == "level_required"
    )
    assert (
        err(
            run,
            "noise reading-add RD-01 --receptor REC-01"
            " --measured-at 2026-03-01T23:30:00Z --measured-dba 120.1",
        )
        == "level_out_of_range"
    )
    assert (
        err(
            run,
            "noise reading-add RD-01 --receptor REC-01"
            " --measured-at 2026-03-01T23:30:00Z --measured-dba 42.5"
            " --wind-speed-ms 61",
        )
        == "wind_speed_out_of_range"
    )
    assert (
        err(
            run,
            "noise reading-add RD-01 --receptor REC-01"
            " --measured-at 2026-03-01T23:30:00 --measured-dba 42.5",
        )
        == "naive_timestamp"
    )
    add_reading(run)
    assert err(
        run,
        "noise reading-add RD-02 --receptor REC-01"
        " --measured-at 2026-03-01T23:30:00Z --measured-dba 40.0",
    ) == ("duplicate_reading_instant")
    assert err(run, "noise reading-status RD-01 validated --on 2026-03-02") == (
        "segregation_of_duties"
    )
    assert (
        err(run, "noise reading-status RD-01 validated --on 2026-02-01", actor="env.lead")
        == "validated_before_reading"
    )
    ok(run, "noise reading-status RD-01 invalidated --on 2026-03-02", actor="env.lead")
    # The instant is free again once invalidated.
    add_reading(run, "RD-02", **{"--measured-dba": "40.0", "--modelled-dba": ""})
    assert ok(run, "noise reading-list --status invalidated")["count"] == 1


def test_exceedance_workflow_end_to_end(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    add_reading(run)
    assert err(run, "noise exceedance RD-01 acknowledge --on 2026-03-03") == (
        "reading_not_validated"
    )
    ok(run, "noise reading-status RD-01 validated --on 2026-03-02", actor="env.lead")
    assert err(run, "noise exceedance RD-01 mitigate --on 2026-03-03") == "bad_transition"
    ack = ok(run, "noise exceedance RD-01 acknowledge --on 2026-03-03")["noise_reading"]
    assert ack["exceedance_status"] == "acknowledged"
    assert err(run, "noise exceedance RD-01 mitigate --on 2026-03-04") == ("mitigation_incomplete")
    add_mitigation(run)
    assert err(run, "noise exceedance RD-01 mitigate --on 2026-03-04") == (
        "mitigation_incomplete"
    )  # planned is not completed
    ok(run, "mitigation status MIT-01 completed --on 2026-03-10")
    mitigated = ok(run, "noise exceedance RD-01 mitigate --on 2026-03-11", actor="ops.lead")[
        "noise_reading"
    ]
    assert mitigated["exceedance_status"] == "mitigated"
    assert err(run, "noise exceedance RD-01 close --on 2026-03-12") == "segregation_of_duties"
    closed = ok(run, "noise exceedance RD-01 close --on 2026-03-12", actor="env.lead")[
        "noise_reading"
    ]
    assert closed["exceedance_status"] == "closed" and closed["exceedance_by"] == "env.lead"
    assert (
        err(run, "noise reading-status RD-01 invalidated --on 2026-03-13", actor="env.lead")
        == "exceedance_in_progress"
    )


def test_exceedance_waive_and_compliant_refusal(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    validated_reading(run)
    assert err(run, "noise exceedance RD-01 waive --on 2026-03-03") == "segregation_of_duties"
    waived = ok(run, "noise exceedance RD-01 waive --on 2026-03-03", actor="env.lead")[
        "noise_reading"
    ]
    assert waived["exceedance_status"] == "waived"
    add_reading(
        run,
        "RD-02",
        **{"--measured-at": "2026-03-02T23:30:00Z", "--measured-dba": "40.0", "--modelled-dba": ""},
    )
    ok(run, "noise reading-status RD-02 validated --on 2026-03-03", actor="env.lead")
    assert err(run, "noise exceedance RD-02 acknowledge --on 2026-03-04") == "no_exceedance"


def test_mitigation_lifecycle_and_links(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    add_receptor(run, "REC-02", **{"--distance-m": "900"})
    active_limit(run)
    validated_reading(run)
    assert (
        err(
            run,
            "mitigation add MIT-01 --receptor REC-02"
            " --action-type barrier --description Fence --planned-on 2026-03-05"
            " --due-on 2026-03-20 --reading RD-01",
        )
        == "mitigation_receptor_mismatch"
    )
    assert (
        err(
            run,
            "mitigation add MIT-01 --receptor REC-01"
            " --action-type barrier --description Fence --planned-on 2026-03-20"
            " --due-on 2026-03-05",
        )
        == "bad_period"
    )
    mitigation = add_mitigation(run, **{"--cost": "1250.50"})
    assert mitigation["cost_cents"] == 125050 and mitigation["cost"] == "1250.50"
    assert mitigation["is_open"] is True
    assert err(run, "mitigation status MIT-01 verified --on 2026-03-06") == "bad_transition"
    assert err(run, "mitigation status MIT-01 completed --on 2026-03-01") == (
        "completed_before_planned"
    )
    ok(run, "mitigation status MIT-01 in_progress")
    done = ok(run, "mitigation status MIT-01 completed --on 2026-03-25")["mitigation"]
    assert done["completed_late"] is True and done["days_to_complete"] == 20
    assert err(run, "mitigation status MIT-01 verified --on 2026-03-26") == (
        "segregation_of_duties"
    )
    verified = ok(run, "mitigation status MIT-01 verified --on 2026-03-26", actor="env.lead")[
        "mitigation"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "env.lead"
    assert ok(run, "mitigation list --reading RD-01")["count"] == 1


def test_noise_summary_and_register(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    validated_reading(run)
    add_reading(
        run,
        "RD-02",
        **{
            "--measured-at": "2026-03-02T23:30:00Z",
            "--measured-dba": "39.0",
            "--modelled-dba": "40.0",
        },
    )
    ok(run, "noise reading-status RD-02 validated --on 2026-03-03", actor="env.lead")
    add_reading(
        run,
        "RD-03",
        **{"--measured-at": "2026-03-03T23:30:00Z", "--measured-dba": "50.0", "--modelled-dba": ""},
    )
    summary = report_payload(run, "noise_summary", "noise summary --site SITE-01", expect=1)
    assert summary["validated_count"] == 2 and summary["recorded_count"] == 1
    assert summary["exceedance_count"] == 1 and summary["exceedance_rate_bp"] == 5000
    assert summary["worst_margin_dba"] == "1.5"
    assert summary["mean_model_bias_tenths"] == 3  # (+15 + -10) / 2 half-up
    assert summary["by_period"][2]["group"] == "night"
    register = report_payload(run, "exceedance_register", "noise exceedances", expect=1)
    assert register["count"] == 1 and register["open_count"] == 1
    assert register["entries"][0]["code"] == "RD-01"
    assert err(run, "noise summary --site SITE-99") == "site_not_found"
    assert err(run, "noise summary --from 2026-03-02 --to 2026-03-01") == "bad_period"


def test_receptor_retire_blockers(seeded: Runner) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    validated_reading(run)
    assert err(run, "receptor status REC-01 retired") == "receptor_exceedance_open"
    ok(run, "noise exceedance RD-01 waive --on 2026-03-03", actor="env.lead")
    retired = ok(run, "receptor status REC-01 retired")["receptor"]
    assert retired["status"] == "retired"
    assert (
        err(
            run,
            "noise limit-add LIM-09 --receptor REC-01 --period day"
            " --limit-dba 45.0 --effective-from 2026-01-01",
        )
        == "receptor_retired"
    )


def test_noise_tables_export_and_audit(seeded: Runner, tmp_path: Path) -> None:
    run = wind_site(seeded)
    add_receptor(run)
    active_limit(run)
    validated_reading(run)
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    assert SCHEMA_VERSION >= 34
    counts = payload["counts"]  # type: ignore[index]
    noise_tables = [name for name in TABLE_ORDER if name in _NOISE_TABLES]
    assert len(noise_tables) == 8
    assert counts["noise_receptors"] == 1 and counts["noise_readings"] == 1
    export_path = tmp_path / "export.json"
    assert run("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["noise_readings"][0]["limit_tenths"] == 430
    assert run("verify", str(export_path))[0] == 0
    status, payload, _ = run("audit", "--entity", "noise_reading", "--code", "RD-01")
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["noise.reading_add", "noise.reading_status"]
