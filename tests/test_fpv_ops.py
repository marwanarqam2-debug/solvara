"""Biofouling, boats/trips, inspections, generation and reports."""

from __future__ import annotations

from tests.conftest import (
    Runner,
    err,
    err_status,
    fpv_active_array,
    fpv_active_boat,
    fpv_add_boat,
    ok,
)


def _fouling(run: Runner, code: str = "FOUL-01", severity: str = "major") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"fpvfouling add {code} --array ARR-01 --observed-on 2026-01-05"
        f" --kind algae --coverage-percent 25 --severity {severity}",
    )["fpv_biofouling"]


def test_biofouling_lifecycle_and_cleaning_trip(seeded: Runner) -> None:
    fpv_active_array(seeded)
    fouling = _fouling(seeded)
    assert fouling["fouled_area_m2"] == 2000
    assert fouling["open"] is True
    ok(seeded, "fpvfouling status FOUL-01 investigating --on 2026-01-06")
    ok(seeded, "fpvfouling status FOUL-01 cleaning --on 2026-01-07")
    # A cleaning trip clears the case when it completes second-person.
    fpv_active_boat(seeded)
    trip = ok(
        seeded,
        "fpvtrip add TRIP-01 --boat BOAT-01 --array ARR-01"
        " --biofouling FOUL-01 --purpose cleaning --trip-on 2026-01-08"
        " --crew-count 4 --wave-m 0.3",
    )["fpv_boat_trip"]
    assert trip["biofouling"] == "FOUL-01"
    assert err(seeded, "fpvtrip status TRIP-01 completed --on 2026-01-08") == (
        "segregation_of_duties"
    )
    ok(seeded, "fpvtrip status TRIP-01 completed --on 2026-01-08", actor="skipper")
    cleared = ok(seeded, "fpvfouling show FOUL-01")["fpv_biofouling"]
    assert cleared["status"] == "cleared"
    # Closing is second-person too.
    assert err(seeded, "fpvfouling status FOUL-01 closed --on 2026-01-09") == (
        "segregation_of_duties"
    )
    closed = ok(seeded, "fpvfouling status FOUL-01 closed --on 2026-01-09", actor="qa.lead")[
        "fpv_biofouling"
    ]
    assert closed["open"] is False
    boat = ok(seeded, "fpvboat show BOAT-01")["fpv_boat"]
    assert boat["completed_trips"] == 1
    assert boat["latest_trip_on"] == "2026-01-08"


def test_boat_and_trip_limits(seeded: Runner) -> None:
    fpv_active_array(seeded)
    # Trips need an active boat.
    fpv_add_boat(seeded)
    assert (
        err_status(
            seeded,
            "fpvtrip add TRIP-01 --boat BOAT-01 --purpose survey"
            " --trip-on 2026-01-08 --crew-count 2 --wave-m 0.2",
        )[1]
        == "boat_not_active"
    )
    ok(seeded, "fpvboat status BOAT-01 active")
    # Crew and wave limits are refused whole, never trimmed.
    assert (
        err(
            seeded,
            "fpvtrip add TRIP-01 --boat BOAT-01 --purpose survey"
            " --trip-on 2026-01-08 --crew-count 9 --wave-m 0.2",
        )
        == "crew_exceeds_capacity"
    )
    assert (
        err(
            seeded,
            "fpvtrip add TRIP-01 --boat BOAT-01 --purpose survey"
            " --trip-on 2026-01-08 --crew-count 2 --wave-m 0.9",
        )
        == "wave_exceeds_boat_limit"
    )
    # Only a cleaning trip names a biofouling case, and it must be
    # in cleaning when the crew is dispatched.
    _fouling(seeded)
    assert (
        err(
            seeded,
            "fpvtrip add TRIP-01 --boat BOAT-01 --array ARR-01"
            " --biofouling FOUL-01 --purpose survey --trip-on 2026-01-08"
            " --crew-count 2 --wave-m 0.2",
        )
        == "trip_fouling_needs_cleaning"
    )
    assert (
        err_status(
            seeded,
            "fpvtrip add TRIP-01 --boat BOAT-01 --array ARR-01"
            " --biofouling FOUL-01 --purpose cleaning --trip-on 2026-01-08"
            " --crew-count 2 --wave-m 0.2",
        )[1]
        == "fouling_not_cleaning"
    )
    ok(
        seeded,
        "fpvtrip add TRIP-01 --boat BOAT-01 --array ARR-01"
        " --purpose inspection --trip-on 2026-01-08 --crew-count 2"
        " --wave-m 0.2",
    )
    # One live trip per boat per day.
    assert (
        err_status(
            seeded,
            "fpvtrip add TRIP-02 --boat BOAT-01 --purpose survey"
            " --trip-on 2026-01-08 --crew-count 2 --wave-m 0.2",
        )[1]
        == "trip_exists"
    )
    # The boat cannot retire with a planned trip.
    assert err_status(seeded, "fpvboat status BOAT-01 retired")[1] == "boat_trips_planned"


def test_mooring_inspection_over_tension(seeded: Runner) -> None:
    fpv_active_array(seeded)
    inspection = ok(
        seeded,
        "fpvinspect add INSP-01 --mooring MOOR-01 --inspected-on 2026-01-10"
        " --tension-kn 60 --wear-percent 12 --result fail",
    )["fpv_mooring_inspection"]
    # 60 kN on a 50 kN rating: flagged, not refused.
    assert inspection["over_tension"] is True
    assert inspection["tension_bp_of_rated"] == 12000
    assert err(seeded, "fpvinspect status INSP-01 verified --on 2026-01-11") == (
        "segregation_of_duties"
    )
    ok(seeded, "fpvinspect status INSP-01 verified --on 2026-01-11", actor="qa.lead")
    mooring = ok(seeded, "fpvmooring show MOOR-01")["fpv_mooring"]
    assert mooring["latest_result"] == "fail"
    assert mooring["latest_wear_bp"] == 1200
    listed = ok(seeded, "fpvinspect list --result fail")["fpv_mooring_inspections"]
    assert [i["code"] for i in listed] == ["INSP-01"]


def test_generation_records_and_report(seeded: Runner) -> None:
    fpv_active_array(seeded)
    record = ok(
        seeded,
        "fpvgen add GEN-01 --array ARR-01 --period-on 2026-01-10"
        " --generated-kwh 2000 --exported-kwh 1900 --irradiation-wh-m2 5000",
    )["fpv_generation"]
    assert record["capacity_factor_bp"] == 1667
    assert record["specific_yield_wh_per_kw"] == 4000
    assert record["performance_ratio_bp"] == 8000
    assert record["house_load_wh"] == 100_000
    # Exported may not exceed generated; one record per array per day.
    assert (
        err(
            seeded,
            "fpvgen add GEN-02 --array ARR-01 --period-on 2026-01-11"
            " --generated-kwh 100 --exported-kwh 200 --irradiation-wh-m2 5000",
        )
        == "exported_exceeds_generated"
    )
    assert (
        err_status(
            seeded,
            "fpvgen add GEN-02 --array ARR-01 --period-on 2026-01-10"
            " --generated-kwh 100 --exported-kwh 90 --irradiation-wh-m2 5000",
        )[1]
        == "generation_exists"
    )
    # Generated may not exceed one day at the 500 kW rating.
    assert (
        err(
            seeded,
            "fpvgen add GEN-02 --array ARR-01 --period-on 2026-01-11"
            " --generated-kwh 13000 --exported-kwh 12000"
            " --irradiation-wh-m2 9000",
        )
        == "generation_exceeds_rating"
    )
    # The report exits 1 while a draft is unconfirmed.
    status, payload, _ = seeded("fpvgen", "report")
    assert status == 1
    assert payload["fpv_generation_report"]["draft_count"] == 1  # type: ignore[index]
    assert err(seeded, "fpvgen status GEN-01 confirmed --on 2026-01-11") == (
        "segregation_of_duties"
    )
    ok(seeded, "fpvgen status GEN-01 confirmed --on 2026-01-11", actor="qa.lead")
    ok(seeded, "fpvgen status GEN-01 locked --on 2026-01-12", actor="qa.lead")
    status, payload, _ = seeded("fpvgen", "report", "--array", "ARR-01")
    assert status == 0
    report = payload["fpv_generation_report"]  # type: ignore[index]
    assert report["generated_wh"] == 2_000_000
    assert report["capacity_factor_bp"] == 1667
    array = ok(seeded, "fpvarray show ARR-01")["fpv_array"]
    assert array["generated_wh"] == 2_000_000
    assert array["generation_days"] == 1


def test_array_report_concern_and_schema(seeded: Runner) -> None:
    from solvara.schema import SCHEMA_VERSION

    assert SCHEMA_VERSION == 82
    assert SCHEMA_VERSION == 82
    assert SCHEMA_VERSION == 82
    assert SCHEMA_VERSION == 82
    fpv_active_array(seeded)
    _fouling(seeded, severity="critical")
    # Serious open biofouling (and no inverter cover) exits 1.
    status, payload, _ = seeded("fpvarray", "report")
    assert status == 1
    report = payload["fpv_array_report"]  # type: ignore[index]
    assert report["serious_fouling"] == 1
    assert report["rated_power_w"] == 500_000
    status, payload, _ = seeded("health")
    assert payload["health"]["schema_version"] == 82  # type: ignore[index]
    assert payload["health"]["schema_version"] == 82  # type: ignore[index]
    assert payload["health"]["schema_version"] == 82  # type: ignore[index]
    assert payload["health"]["schema_version"] == 82  # type: ignore[index]


def test_cli_surface_mutating_classification() -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    for group in (
        "fpvreservoir",
        "fpvarray",
        "fpvmooring",
        "fpvinverter",
        "fpvlevel",
        "fpvfouling",
        "fpvinspect",
        "fpvboat",
        "fpvtrip",
        "fpvgen",
    ):
        for leaf in ("add", "status"):
            assert f"{group} {leaf}" in leaves
            assert f"{group} {leaf}" in MUTATING
        for leaf in ("list", "show"):
            assert f"{group} {leaf}" in leaves
            assert f"{group} {leaf}" not in MUTATING
    for report in ("fpvreservoir report", "fpvarray report", "fpvgen report"):
        assert report in leaves and report not in MUTATING
