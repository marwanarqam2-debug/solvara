"""Demand-response aggregators and programs: envelope and activation."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

AGG = (
    "draagg add AGG-01 --site SITE-01 --name FlexPool --market capacity"
    " --grid-operator GridCo --license-ref LIC-77 --max-capacity-kw 1000"
    " --participant-share-percent 80 --registered-on 2026-12-01"
)
PRG = (
    "draprog add PRG-01 --aggregator AGG-01 --name WinterPeak"
    " --kind peak_shaving --starts-on 2027-01-01 --ends-on 2027-04-01"
    " --committed-capacity-kw 600 --availability-usd-per-kw-month 2"
    " --performance-usd-per-mwh 100 --penalty-usd-per-mwh 150"
)


def active_aggregator(run: Runner, code: str = "AGG-01") -> None:
    ok(run, AGG.replace("AGG-01", code))
    ok(run, f"draagg status {code} active")


def add_program(run: Runner, code: str = "PRG-01", **over: str) -> dict:  # type: ignore[type-arg]
    text = PRG.replace("PRG-01", code)
    for flag, value in over.items():
        text = text.replace(flag, value, 1)
    return ok(run, text)["dra_program"]  # type: ignore[return-value]


def active_program(run: Runner, code: str = "PRG-01") -> None:
    add_program(run, code)
    ok(run, f"draprog status {code} active --on 2026-12-15", actor="grid.lead")


def test_aggregator_lifecycle_and_presentation(seeded: Runner) -> None:
    payload = ok(seeded, AGG)
    agg = payload["dra_aggregator"]
    assert agg["status"] == "draft" and agg["site"] == "SITE-01"
    assert agg["max_capacity_w"] == 1_000_000 and agg["max_capacity_kw"] == "1000.000"
    assert agg["participant_share_bp"] == 8000
    assert agg["participant_share_percent"] == "80.00%"
    assert err(seeded, AGG) == "duplicate_code"
    ok(seeded, "draagg status AGG-01 active")
    ok(seeded, "draagg status AGG-01 suspended")
    ok(seeded, "draagg status AGG-01 active")
    shown = ok(seeded, "draagg show AGG-01")["dra_aggregator"]
    assert shown["status"] == "active" and shown["license_ref"] == "LIC-77"
    listed = ok(seeded, "draagg list --site SITE-01 --status active --market capacity")
    assert [row["code"] for row in listed["dra_aggregators"]] == ["AGG-01"]
    assert ok(seeded, "draagg list --market energy")["dra_aggregators"] == []


def test_aggregator_activation_needs_registration(seeded: Runner) -> None:
    ok(seeded, AGG.replace(" --registered-on 2026-12-01", ""))
    assert err(seeded, "draagg status AGG-01 active") == "dra_aggregator_not_registered"
    ok(seeded, "draagg status AGG-01 retired")
    assert err(seeded, "draagg status AGG-01 active") == "bad_transition"


def test_aggregator_validation(seeded: Runner) -> None:
    assert err(seeded, AGG.replace("--site SITE-01", "--site NOPE-01")) == "site_not_found"
    assert err(seeded, AGG.replace("--max-capacity-kw 1000", "--max-capacity-kw 0")) == (
        "non_positive_value"
    )
    assert (
        err(seeded, AGG.replace("--participant-share-percent 80", "--participant-share-percent 0"))
        == "percent_out_of_range"
    )
    assert (
        err(
            seeded, AGG.replace("--participant-share-percent 80", "--participant-share-percent 101")
        )
        == "percent_out_of_range"
    )
    assert err(seeded, "draagg show AGG-99") == "dra_aggregator_not_found"


def test_program_drafting_checks_envelope_and_window(seeded: Runner) -> None:
    active_aggregator(seeded)
    program = add_program(seeded)
    assert program["status"] == "draft" and program["aggregator"] == "AGG-01"
    assert program["committed_capacity_w"] == 600_000
    assert program["availability_cents_per_kw_month"] == 200
    assert program["performance_cents_per_mwh"] == 10_000
    assert program["penalty_cents_per_mwh"] == 15_000
    assert (
        err(
            seeded,
            PRG.replace("PRG-01", "PRG-02").replace(
                "--committed-capacity-kw 600", "--committed-capacity-kw 1001"
            ),
        )
        == "dra_program_above_maximum"
    )
    assert (
        err(
            seeded,
            PRG.replace("PRG-01", "PRG-02").replace("--ends-on 2027-04-01", "--ends-on 2027-01-01"),
        )
        == "dra_program_window_invalid"
    )
    assert (
        err(
            seeded,
            PRG.replace("PRG-01", "PRG-02").replace(
                "--performance-usd-per-mwh 100", "--performance-usd-per-mwh -1"
            ),
        )
        == "negative_value"
    )
    assert err(seeded, PRG.replace("--aggregator AGG-01", "--aggregator AGG-99")) == (
        "dra_aggregator_not_found"
    )


def test_program_activation_second_person_and_overlap(seeded: Runner) -> None:
    active_aggregator(seeded)
    active_program(seeded)
    shown = ok(seeded, "draprog show PRG-01")["dra_program"]
    assert shown["status"] == "active" and shown["confirmed_by"] == "grid.lead"
    assert shown["confirmed_on"] == "2026-12-15"
    # A second overlapping program would sell the same load twice.
    add_program(
        seeded,
        "PRG-02",
        **{"--committed-capacity-kw 600": "--committed-capacity-kw 500"},
    )
    assert err(seeded, "draprog status PRG-02 active --on 2026-12-16", actor="ops.lead") == (
        "segregation_of_duties"
    )
    assert err(seeded, "draprog status PRG-02 active --on 2026-12-16", actor="grid.lead") == (
        "dra_capacity_exceeded"
    )
    # The same commitment after PRG-01 ends fits the envelope.
    add_program(
        seeded,
        "PRG-03",
        **{
            "--starts-on 2027-01-01": "--starts-on 2027-04-01",
            "--ends-on 2027-04-01": "--ends-on 2027-07-01",
            "--committed-capacity-kw 600": "--committed-capacity-kw 500",
        },
    )
    ok(seeded, "draprog status PRG-03 active --on 2026-12-16", actor="grid.lead")
    listed = ok(seeded, "draprog list --aggregator AGG-01 --status active")
    assert [row["code"] for row in listed["dra_programs"]] == ["PRG-01", "PRG-03"]


def test_program_activation_needs_active_aggregator(seeded: Runner) -> None:
    ok(seeded, AGG)  # draft aggregator
    add_program(seeded)
    assert err(seeded, "draprog status PRG-01 active --on 2026-12-15", actor="grid.lead") == (
        "dra_aggregator_not_active"
    )
    ok(seeded, "draagg status AGG-01 active")
    ok(seeded, "draprog status PRG-01 active --on 2026-12-15", actor="grid.lead")
    # Retirement is refused while the program is active.
    assert err(seeded, "draagg status AGG-01 retired") == "dra_aggregator_programs_open"
    ok(seeded, "draprog status PRG-01 cancelled")
    ok(seeded, "draagg status AGG-01 retired")
    assert err(seeded, PRG.replace("PRG-01", "PRG-09")) == "dra_aggregator_retired"
