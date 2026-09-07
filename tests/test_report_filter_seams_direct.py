"""Direct pins for the declared report-filter and share seams.

Fifteen report modules each carried a ``require_report_*`` body
restating ``validate.optional_choice`` plus an unreachable
``# pragma: no cover`` refusal (the validator raises first); they
now declare ``validate.choice_filter``. The battery-swap and
offshore-hydrogen registers likewise hand-rolled their pass/active
shares instead of declaring ``report_rows.share_checker`` like the
CO2-concrete and waste-heat registers, and their reports carried
private grouping/ageing copies whose age parse error always named
``checked_on`` even for a swap, batch, run or production day.
These suites pin every declaration's observable contract: None
passes, a listed choice passes (stripped), anything else is the
typed ``bad_choice`` naming the field, shares are half-up basis
points with ``None`` on an empty listing, grouping keeps order,
and ageing names its own anchor column.
"""

from __future__ import annotations

from datetime import date

import pytest

from solvara import (
    bswap_checks,
    bswap_lots,
    bswap_reports,
    bswap_stations,
    bswap_swaps,
    ccon_reports,
    cspt_reports,
    dac_reports,
    dcw_reports,
    dri_reports,
    egs_reports,
    gcb_reports,
    gck_reports,
    giga_reports,
    ihp_reports,
    ofs_reports,
    ohp_marine_checks,
    ohp_platforms,
    ohp_reports,
    ohp_runs,
    ohp_stacks,
    saf_reports,
    solcast_reports,
)
from solvara.errors import ValidationError
from solvara.report_rows import age_days, count_flag, count_where, share_bp, total_of

# (filter, field, every valid choice) for each declared report filter.
FILTERS = [
    (
        bswap_reports.require_report_vehicle_kind,
        "vehicle_kind",
        ("passenger_car", "van", "truck"),
    ),
    (
        ccon_reports.require_report_product_kind,
        "product_kind",
        ("precast", "masonry_block", "paver"),
    ),
    (
        cspt_reports.require_report_status,
        "status",
        ("draft", "active", "suspended", "retired"),
    ),
    (
        dac_reports.require_report_sorbent_kind,
        "sorbent_kind",
        ("amine_silica", "zeolite", "mof", "carbonate"),
    ),
    (
        dcw_reports.require_report_source_kind,
        "source_kind",
        ("crac_air", "liquid_loop", "immersion"),
    ),
    (
        dri_reports.require_report_feed_kind,
        "feed_kind",
        ("pellet", "lump", "fines", "blend"),
    ),
    (
        egs_reports.require_report_role,
        "role",
        ("injector", "producer", "monitor"),
    ),
    (
        gcb_reports.require_report_fuel_kind,
        "fuel_kind",
        ("methanol", "ammonia"),
    ),
    (
        gck_reports.require_report_heating_kind,
        "heating_kind",
        ("plasma", "induction", "resistive", "microwave"),
    ),
    (
        giga_reports.require_report_chemistry,
        "chemistry",
        ("lfp", "nmc", "nca", "lto"),
    ),
    (
        ihp_reports.require_report_source_kind,
        "source_kind",
        ("waste_heat", "river", "seawater", "ground", "air", "sewage"),
    ),
    (
        ofs_reports.require_report_kind,
        "kind",
        ("monopile", "jacket", "tripod", "gravity"),
    ),
    (
        ohp_reports.require_report_platform_kind,
        "platform_kind",
        ("fixed_jacket", "semi_submersible", "spar", "tension_leg"),
    ),
    (
        saf_reports.require_report_route,
        "route",
        ("fischer_tropsch", "methanol_to_jet", "alcohol_to_jet"),
    ),
    (
        solcast_reports.require_report_kind,
        "sensor_kind",
        ("pyranometer", "pyrheliometer", "reference_cell", "sky_imager"),
    ),
]


@pytest.mark.parametrize(("filter_fn", "field", "choices"), FILTERS)
def test_report_filter_none_passes_through(filter_fn, field, choices) -> None:  # type: ignore[no-untyped-def]
    assert filter_fn(None) is None


@pytest.mark.parametrize(("filter_fn", "field", "choices"), FILTERS)
def test_report_filter_accepts_every_listed_choice(filter_fn, field, choices) -> None:  # type: ignore[no-untyped-def]
    for choice in choices:
        assert filter_fn(choice) == choice


@pytest.mark.parametrize(("filter_fn", "field", "choices"), FILTERS)
def test_report_filter_strips_surrounding_space(filter_fn, field, choices) -> None:  # type: ignore[no-untyped-def]
    assert filter_fn(f"  {choices[0]}  ") == choices[0]


@pytest.mark.parametrize(("filter_fn", "field", "choices"), FILTERS)
def test_report_filter_refuses_unlisted_choice(filter_fn, field, choices) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError) as exc:
        filter_fn("not_a_real_choice")
    assert exc.value.code == "bad_choice"
    assert field in str(exc.value)
    for choice in choices:
        assert choice in str(exc.value)


@pytest.mark.parametrize(("filter_fn", "field", "choices"), FILTERS)
def test_report_filter_refuses_blank_and_case_variants(filter_fn, field, choices) -> None:  # type: ignore[no-untyped-def]
    for bad in ("", "   ", choices[0].upper(), f"{choices[0]}s"):
        with pytest.raises(ValidationError) as exc:
            filter_fn(bad)
        assert exc.value.code == "bad_choice"


# (share function, counted field, counted value, other value)
SHARES = [
    (bswap_checks.pass_share_bp, "result", "pass", "fail"),
    (bswap_lots.pass_share_bp, "result", "pass", "fail"),
    (bswap_swaps.pass_share_bp, "result", "pass", "fail"),
    (bswap_stations.active_share_bp, "status", "active", "draft"),
    (ohp_marine_checks.pass_share_bp, "result", "pass", "fail"),
    (ohp_runs.pass_share_bp, "result", "pass", "fail"),
    (ohp_stacks.pass_share_bp, "result", "pass", "fail"),
    (ohp_platforms.active_share_bp, "status", "active", "retired"),
]


@pytest.mark.parametrize(("share_fn", "field", "counted", "other"), SHARES)
def test_declared_share_empty_listing_is_none(share_fn, field, counted, other) -> None:  # type: ignore[no-untyped-def]
    assert share_fn([]) is None


@pytest.mark.parametrize(("share_fn", "field", "counted", "other"), SHARES)
def test_declared_share_all_and_none_counted(share_fn, field, counted, other) -> None:  # type: ignore[no-untyped-def]
    assert share_fn([{field: counted}] * 4) == 10_000
    assert share_fn([{field: other}] * 4) == 0


@pytest.mark.parametrize(("share_fn", "field", "counted", "other"), SHARES)
def test_declared_share_half_up_basis_points(share_fn, field, counted, other) -> None:  # type: ignore[no-untyped-def]
    rows = [{field: counted}, {field: other}, {field: other}]
    assert share_fn(rows) == 3333
    rows = [{field: counted}] * 2 + [{field: other}]
    assert share_fn(rows) == 6667
    rows = [{field: counted}] + [{field: other}] * 7
    assert share_fn(rows) == 1250
    # 1/32 = 312.5 bp rounds half-up, never to even.
    rows = [{field: counted}] + [{field: other}] * 31
    assert share_fn(rows) == 313


@pytest.mark.parametrize(("share_fn", "field", "counted", "other"), SHARES)
def test_declared_share_counts_only_the_named_value(share_fn, field, counted, other) -> None:  # type: ignore[no-untyped-def]
    rows = [{field: counted}, {field: "void"}, {field: other}, {field: counted}]
    assert share_fn(rows) == 5000


# (grouper, parent column) for the four newest reports.
GROUPERS = [
    (bswap_reports._by_station, "station_id"),
    (ccon_reports._by_chamber, "chamber_id"),
    (dcw_reports._by_plant, "plant_id"),
    (ohp_reports._by_platform, "platform_id"),
]


@pytest.mark.parametrize(("grouper", "column"), GROUPERS)
def test_report_grouper_buckets_by_parent_keeping_order(grouper, column) -> None:  # type: ignore[no-untyped-def]
    rows = [
        {column: 2, "code": "B-1"},
        {column: 1, "code": "A-1"},
        {column: 2, "code": "B-2"},
        {column: 1, "code": "A-2"},
        {column: 3, "code": "C-1"},
    ]
    grouped = grouper(rows)
    assert [row["code"] for row in grouped[1]] == ["A-1", "A-2"]
    assert [row["code"] for row in grouped[2]] == ["B-1", "B-2"]
    assert [row["code"] for row in grouped[3]] == ["C-1"]
    assert 4 not in grouped


@pytest.mark.parametrize(("grouper", "column"), GROUPERS)
def test_report_grouper_empty_and_string_ids(grouper, column) -> None:  # type: ignore[no-untyped-def]
    assert grouper([]) == {}
    grouped = grouper([{column: "7", "code": "X-1"}])
    assert list(grouped) == [7]


@pytest.mark.parametrize(
    ("anchor", "latest", "expected"),
    [
        ("swapped_on", "2027-01-01", 14),
        ("cured_on", "2027-01-10", 5),
        ("ran_on", "2027-01-15", 0),
        ("produced_on", "2026-12-31", 15),
        ("checked_on", "2027-01-14", 1),
        ("checked_on", None, None),
        ("swapped_on", "", None),
        # A record after the as-of day ages negatively; the report
        # cadence comparisons, not the age, decide staleness.
        ("checked_on", "2027-01-20", -5),
    ],
)
def test_age_days_names_and_counts_its_anchor(anchor, latest, expected) -> None:  # type: ignore[no-untyped-def]
    assert age_days(date(2027, 1, 15), latest, anchor) == expected


@pytest.mark.parametrize(
    "anchor", ["swapped_on", "cured_on", "ran_on", "produced_on", "checked_on"]
)
def test_age_days_parse_error_names_its_own_anchor(anchor) -> None:  # type: ignore[no-untyped-def]
    # The private copies always said checked_on, so a corrupt swap
    # or production day was reported against the wrong column.
    with pytest.raises(ValidationError) as exc:
        age_days(date(2027, 1, 15), "not-a-day", anchor)
    assert exc.value.code == "bad_date"
    assert anchor in str(exc.value)


def test_report_row_totals_counts_and_share_agree() -> None:
    presented = [
        {"status": "active", "concern": True, "swaps": 3, "failed": 1},
        {"status": "draft", "concern": False, "swaps": 0, "failed": 0},
        {"status": "active", "concern": False, "swaps": 2, "failed": None},
    ]
    assert total_of(presented, "swaps") == 5
    assert total_of(presented, "failed") == 1
    assert total_of([], "swaps") == 0
    assert count_where(presented, "status", "active") == 2
    assert count_where(presented, "status", "retired") == 0
    assert count_flag(presented, "concern") == 1
    assert count_flag([], "concern") == 0
    assert share_bp(presented, "status", "active") == 6667
    assert share_bp([], "status", "active") is None
    assert share_bp(presented, "status", "active", "draft") == 10_000
