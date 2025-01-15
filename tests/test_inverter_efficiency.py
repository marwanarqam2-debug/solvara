"""Inverter efficiency: DC input, AC output, export, clipping.

Everything is seeded through the CLI entry point (site, asset,
topology link, meter and reading lifecycles). The default window
is January 2026: a baseline reading on 2026-01-01 and a closing
reading on 2026-02-01 give one clean interval covering it.

The oracle helpers recompute basis points with ``Fraction``
arithmetic independently of the implementation, so generated
scenarios pin the exact fraction and its half-up rounding, not
just the rounded headline.
"""

from __future__ import annotations

import random
from fractions import Fraction

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner

FROM = "2026-01-01"
TO = "2026-02-01"
START = "2026-01-01T00:00:00Z"
END = "2026-02-01T00:00:00Z"

_STATUS_PATHS = {
    "planned": (),
    "installed": ("installed",),
    "operating": ("installed", "operating"),
    "maintenance": ("installed", "maintenance"),
    "faulted": ("installed", "operating", "faulted"),
    "curtailed": ("installed", "operating", "curtailed"),
    "decommissioned": ("decommissioned",),
}


def bp(numerator: int, denominator: int) -> int | None:
    """Half-up basis points, the test-side oracle."""
    if denominator == 0:
        return None
    value = Fraction(numerator * 10_000, denominator)
    floor = value.numerator // value.denominator
    return floor + (1 if value - floor >= Fraction(1, 2) else 0)


def eff(run: Runner, *extra: str, frm: str = FROM, to: str = TO) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("inverter", "efficiency", "--from", frm, "--to", to, *extra)
    report = (
        payload["inverter_efficiency"]
        if isinstance(payload, dict) and "inverter_efficiency" in payload
        else {}
    )
    return status, report, text


def inv(report: dict, code: str = "INV-01") -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["inverters"] if entry["inverter"] == code)


def site_row(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(entry for entry in report["sites"] if entry["site"] == code)


def add_site(run: Runner, code: str = "SITE-01", *, kind: str = "solar") -> None:
    status, payload, _ = run(
        "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "10000"
    )
    assert status == 0, payload


def add_asset(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "solar_array",
    rated_kw: int = 120,
    status: str = "operating",
) -> None:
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
        str(rated_kw),
    ]
    if kind == "battery":
        argv += ["--capacity-kwh", "200"]
    assert run(*argv)[0] == 0, argv
    for step in _STATUS_PATHS[status]:
        assert run("asset", "status", code, step)[0] == 0, (code, step)


def link(
    run: Runner,
    code: str,
    parent: str,
    child: str,
    *,
    kind: str = "string_of",
    valid_from: str = "2025-12-01",
) -> None:
    argv = (
        "topology",
        "link",
        code,
        "--parent",
        parent,
        "--child",
        child,
        "--kind",
        kind,
        "--valid-from",
        valid_from,
    )
    assert run(*argv)[0] == 0, argv


def add_meter(
    run: Runner,
    code: str,
    *,
    site: str = "SITE-01",
    kind: str = "generation",
    asset: str | None = None,
    multiplier: int = 1,
) -> None:
    argv = ["meter", "add", code, "--site", site, "--kind", kind]
    if asset is not None:
        argv += ["--asset", asset]
    if multiplier != 1:
        argv += ["--multiplier", str(multiplier)]
    assert run(*argv)[0] == 0, argv


def reading(
    run: Runner,
    meter: str,
    at: str,
    cumulative_wh: int,
    *,
    quality: str | None = None,
    reset: bool = False,
) -> None:
    argv = [
        "reading",
        "add",
        meter,
        "--at",
        at,
        "--cumulative-kwh",
        f"{cumulative_wh // 1000}.{cumulative_wh % 1000:03d}",
    ]
    if quality is not None:
        argv += ["--quality", quality]
    if reset:
        argv += ["--reset", "--note", "meter replaced"]
    status, payload, _ = run(*argv)
    assert status == 0, (argv, payload)


def series(run: Runner, meter: str, points: list[tuple[str, int]]) -> None:
    """Cumulative readings from (timestamp, cumulative Wh) points."""
    for at, cumulative in points:
        reading(run, meter, at, cumulative)


def energy_series(
    run: Runner,
    meter: str,
    energies: list[tuple[str, int]],
    *,
    baseline_wh: int = 0,
    start: str = START,
) -> None:
    """Baseline at ``start`` plus one reading per (end, Wh) step."""
    reading(run, meter, start, baseline_wh)
    cumulative = baseline_wh
    for at, energy in energies:
        cumulative += energy
        reading(run, meter, at, cumulative)


def seed_pair(
    run: Runner,
    *,
    site: str = "SITE-01",
    inv_code: str = "INV-01",
    pv_code: str = "PV-01",
    dc_wh: int = 10_000_000,
    ac_wh: int = 9_700_000,
    pv_kw: int = 120,
    inv_kw: int = 100,
    create_site: bool = True,
    site_kind: str = "solar",
    link_kind: str = "string_of",
    valid_from: str = "2025-12-01",
    dc_meter: bool = True,
    ac_meter: bool = True,
    do_link: bool = True,
    readings: bool = True,
    inv_status: str = "operating",
    pv_status: str = "operating",
    baseline_wh: int = 0,
) -> None:
    """One array wired under one inverter, clean January meters."""
    if create_site:
        add_site(run, site, kind=site_kind)
    add_asset(run, pv_code, site=site, kind="solar_array", rated_kw=pv_kw, status=pv_status)
    add_asset(run, inv_code, site=site, kind="inverter", rated_kw=inv_kw, status=inv_status)
    if do_link:
        link(run, f"LNK-{inv_code}", inv_code, pv_code, kind=link_kind, valid_from=valid_from)
    if dc_meter:
        add_meter(run, f"M-DC-{inv_code}", site=site, asset=pv_code)
        if readings:
            energy_series(run, f"M-DC-{inv_code}", [(END, dc_wh)], baseline_wh=baseline_wh)
    if ac_meter:
        add_meter(run, f"M-AC-{inv_code}", site=site, asset=inv_code)
        if readings:
            energy_series(run, f"M-AC-{inv_code}", [(END, ac_wh)], baseline_wh=baseline_wh)


def seed_export(
    run: Runner,
    *,
    site: str = "SITE-01",
    code: str = "M-EXP-01",
    export_wh: int = 9_000_000,
    import_wh: int | None = None,
) -> None:
    add_meter(run, code, site=site, kind="export")
    energy_series(run, code, [(END, export_wh)])
    if import_wh is not None:
        add_meter(run, "M-IMP-01", site=site, kind="import")
        energy_series(run, "M-IMP-01", [(END, import_wh)])


# ---------------------------------------------------------------- basics


def test_clean_inverter_efficiency(run: Runner) -> None:
    seed_pair(run)
    status, report, _ = eff(run)
    assert status == 0
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["ac_output_wh"] == 9_700_000
    assert entry["losses_wh"] == 300_000
    assert entry["efficiency_bp"] == 9700
    assert entry["loss_bp"] == 300
    assert entry["dc_ac_ratio_bp"] == 12_000
    assert entry["judged"] is True
    assert entry["partial"] is False
    assert entry["partial_reasons"] == []
    assert entry["breach"] is False
    assert entry["input_meters"] == ["M-DC-INV-01"]
    assert entry["output_meters"] == ["M-AC-INV-01"]
    assert entry["input_assets"][0]["asset"] == "PV-01"
    assert entry["input_assets"][0]["dc_input_wh"] == 10_000_000
    assert report["compliant"] is True
    assert report["attention_required"] is False
    assert report["rollup"]["clean_efficiency_bp"] == 9700
    assert report["rollup"]["worst_inverter"] == "INV-01"


def test_docs_example(run: Runner) -> None:
    seed_pair(run, ac_wh=9_400_000)
    seed_export(run)
    status, report, _ = eff(run)
    assert status == 1
    entry = inv(report)
    assert entry["efficiency_bp"] == 9400
    assert entry["losses_wh"] == 600_000
    assert entry["dc_ac_ratio_bp"] == 12_000
    assert site_row(report)["export_capture_bp"] == 9574
    assert report["breaches"][0]["inverter"] == "INV-01"
    status, report, _ = eff(run, "--min-efficiency-bp", "9400")
    assert status == 0
    assert inv(report)["breach"] is False


def test_report_shape_and_rules(run: Runner) -> None:
    seed_pair(run)
    _, report, _ = eff(run)
    assert report["from"] == FROM
    assert report["to"] == TO
    assert report["site"] is None
    assert report["min_efficiency_bp"] == 9500
    assert report["clip_threshold_bp"] == 9900
    assert report["worst_limit"] == 10
    assert report["window_days"] == 31
    assert "string_of" in report["rules"]["dc_input"]
    assert "not pure efficiency" in report["rules"]["export_capture"]
    assert "upper bound" in report["rules"]["clipping"]
    assert inv(report)["clipping_loss_wh"] is None
    assert inv(report)["clipping_loss_basis"] == "not_observable_without_dc_potential"


def test_capacity_factor(run: Runner) -> None:
    seed_pair(run)
    _, report, _ = eff(run)
    expected = bp(9_700_000 * 3600, 100_000 * 31 * 86_400)
    assert inv(report)["ac_capacity_factor_bp"] == expected


def test_kwh_and_kw_renderings(run: Runner) -> None:
    seed_pair(run, dc_wh=10_123_456, ac_wh=9_876_543)
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_kwh"] == "10123.456"
    assert entry["ac_output_kwh"] == "9876.543"
    assert entry["rated_kw"] == "100.000"
    assert entry["efficiency_bp"] == bp(9_876_543, 10_123_456)


def test_empty_fleet(run: Runner) -> None:
    status, report, _ = eff(run)
    assert status == 0
    assert report["inverters"] == []
    assert report["sites"] == []
    assert report["rollup"]["inverters"] == 0
    assert report["rollup"]["efficiency_bp"] is None
    assert report["rollup"]["clean_efficiency_bp"] is None
    assert report["rollup"]["worst_inverter"] is None
    assert report["worst"] == []
    assert report["rollup"]["sites"] == 0


def test_site_without_inverters(run: Runner) -> None:
    add_site(run)
    status, report, _ = eff(run, "--site", "SITE-01")
    assert status == 0
    row = site_row(report)
    assert row["inverters"] == 0
    assert row["efficiency_bp"] is None
    assert row["export_partial_reasons"] == ["no_export_meter"]
    assert report["site"] == "SITE-01"


def test_unknown_site_is_an_error(run: Runner) -> None:
    status, payload, _ = run(
        "inverter", "efficiency", "--from", FROM, "--to", TO, "--site", "NOPE-01"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize(
    ("frm", "to", "code"),
    [
        (TO, FROM, "bad_period"),
        (FROM, FROM, "bad_period"),
        ("2026-13-01", TO, "bad_date"),
        (FROM, "not-a-date", "bad_date"),
    ],
)
def test_bad_window(run: Runner, frm: str, to: str, code: str) -> None:
    status, payload, _ = run("inverter", "efficiency", "--from", frm, "--to", to)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


@pytest.mark.parametrize(
    "extra",
    [
        ("--min-efficiency-bp", "0"),
        ("--min-efficiency-bp", "10001"),
        ("--min-efficiency-bp", "-5"),
        ("--clip-threshold-bp", "0"),
        ("--clip-threshold-bp", "10001"),
        ("--worst", "0"),
        ("--worst", "101"),
        ("--worst", "-1"),
    ],
)
def test_bad_options(run: Runner, extra: tuple[str, str]) -> None:
    status, payload, _ = run("inverter", "efficiency", "--from", FROM, "--to", TO, *extra)
    assert status == 2
    assert payload["error"] in ("bad_threshold", "bad_worst_limit")  # type: ignore[index]


def test_missing_from_is_an_argparse_error(run: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run("inverter", "efficiency", "--to", TO)
    assert excinfo.value.code == 2


def test_leaf_is_not_mutating(run: Runner) -> None:
    assert "inverter efficiency" not in MUTATING
    seed_pair(run)
    first = eff(run)
    second = eff(run)
    assert first[0] == second[0] == 0
    assert first[1] == second[1]


# ------------------------------------------------------------- thresholds


@pytest.mark.parametrize(
    ("dc_wh", "ac_wh", "expected_bp", "breach"),
    [
        (10_000_000, 10_000_000, 10_000, False),
        (10_000_000, 9_500_000, 9500, False),
        (10_000_000, 9_499_999, 9500, True),
        (10_000_000, 9_000_000, 9000, True),
        (10_000_000, 0, 0, True),
        (3_000_000, 2_000_000, 6667, True),
        (20_000, 1_000, 500, True),
        (10_000_000, 10_100_000, 10_100, False),
    ],
)
def test_efficiency_table(
    run: Runner, dc_wh: int, ac_wh: int, expected_bp: int, breach: bool
) -> None:
    seed_pair(run, dc_wh=dc_wh, ac_wh=ac_wh)
    status, report, _ = eff(run)
    entry = inv(report)
    assert entry["efficiency_bp"] == expected_bp == bp(ac_wh, dc_wh)
    assert entry["breach"] is breach
    assert status == (1 if breach else 0)


def test_breach_compares_exact_fraction_not_rounded(run: Runner) -> None:
    # 2/3 rounds to 6667 bp but is exactly below a 6667 threshold.
    seed_pair(run, dc_wh=3_000_000, ac_wh=2_000_000)
    status, report, _ = eff(run, "--min-efficiency-bp", "6667")
    assert inv(report)["efficiency_bp"] == 6667
    assert status == 1
    status, report, _ = eff(run, "--min-efficiency-bp", "6666")
    assert status == 0
    assert inv(report)["breach"] is False


def test_half_up_rounding(run: Runner) -> None:
    # 1/20000 is exactly 0.5 bp and rounds up to 1.
    seed_pair(run, dc_wh=20_000, ac_wh=1)
    _, report, _ = eff(run)
    assert inv(report)["efficiency_bp"] == 1


def test_above_100_flagged_not_clamped(run: Runner) -> None:
    seed_pair(run, dc_wh=10_000_000, ac_wh=10_500_000)
    status, report, _ = eff(run)
    entry = inv(report)
    assert status == 0
    assert entry["efficiency_bp"] == 10_500
    assert entry["losses_wh"] == -500_000
    assert entry["loss_bp"] == -500
    assert "efficiency_above_100" in entry["flags"]
    assert report["rollup"]["above_100_inverters"] == 1


def test_zero_dc_input_not_judged(run: Runner) -> None:
    seed_pair(run, dc_wh=0, ac_wh=0)
    status, report, _ = eff(run)
    entry = inv(report)
    assert status == 0
    assert entry["efficiency_bp"] is None
    assert entry["judged"] is False
    assert entry["partial"] is False
    assert "zero_dc_input" in entry["flags"]
    assert report["insufficient"][0]["inverter"] == "INV-01"
    assert report["rollup"]["clean_efficiency_bp"] is None


def test_zero_ac_output_breaches(run: Runner) -> None:
    seed_pair(run, ac_wh=0)
    status, report, _ = eff(run)
    assert status == 1
    assert inv(report)["efficiency_bp"] == 0
    assert "below_threshold" in inv(report)["flags"]


@pytest.mark.parametrize(
    "status_name", ["installed", "operating", "maintenance", "faulted", "curtailed"]
)
def test_installed_statuses_included(run: Runner, status_name: str) -> None:
    seed_pair(run, inv_status=status_name)
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["status"] == status_name
    assert inv(report)["judged"] is True


@pytest.mark.parametrize("status_name", ["planned", "decommissioned"])
def test_uninstalled_inverters_excluded(run: Runner, status_name: str) -> None:
    # A decommissioned asset cannot be linked, so decommission
    # after seeding; planned assets link fine.
    seed_pair(
        run,
        inv_status="operating" if status_name == "decommissioned" else status_name,
        ac_wh=1_000_000,
    )
    if status_name == "decommissioned":
        assert run("asset", "status", "INV-01", "decommissioned")[0] == 0
    status, report, _ = eff(run)
    assert status == 0
    assert report["inverters"] == []
    assert report["excluded_inverters"] == [
        {"inverter": "INV-01", "site": "SITE-01", "status": status_name}
    ]
    assert report["rollup"]["excluded_inverters"] == 1


def test_input_asset_not_installed_flagged(run: Runner) -> None:
    seed_pair(run, pv_status="planned")
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["judged"] is True
    assert "input_asset_not_installed" in inv(report)["flags"]


def test_combiner_link_counts_as_input(run: Runner) -> None:
    seed_pair(run, link_kind="combiner_of")
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["input_assets"][0]["link_kinds"] == ["combiner_of"]


def test_baseline_cumulative_ignored(run: Runner) -> None:
    seed_pair(run, baseline_wh=55_000_000)
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["ac_output_wh"] == 9_700_000


def test_multiplier_applies(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01", multiplier=10)
    add_meter(run, "M-AC", asset="INV-01", multiplier=10)
    energy_series(run, "M-DC", [(END, 1_000_000)])
    energy_series(run, "M-AC", [(END, 970_000)])
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["efficiency_bp"] == 9700


def test_reading_after_window_ignored(run: Runner) -> None:
    seed_pair(run)
    reading(run, "M-DC-INV-01", "2026-03-01T00:00:00Z", 99_000_000)
    reading(run, "M-AC-INV-01", "2026-03-01T00:00:00Z", 98_000_000)
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["judged"] is True


def test_interval_ending_at_from_excluded(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    series(
        run,
        "M-DC",
        [("2025-12-01T00:00:00Z", 0), (START, 5_000_000), (END, 15_000_000)],
    )
    series(
        run,
        "M-AC",
        [("2025-12-01T00:00:00Z", 0), (START, 4_000_000), (END, 13_700_000)],
    )
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["ac_output_wh"] == 9_700_000
    assert inv(report)["judged"] is True


def test_subwindow(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    mid = "2026-01-16T00:00:00Z"
    energy_series(run, "M-DC", [(mid, 4_000_000), (END, 6_000_000)])
    energy_series(run, "M-AC", [(mid, 3_800_000), (END, 5_900_000)])
    status, report, _ = eff(run, frm="2026-01-16", to=TO)
    assert status == 0
    assert inv(report)["dc_input_wh"] == 6_000_000
    assert inv(report)["efficiency_bp"] == bp(5_900_000, 6_000_000)
    assert report["window_days"] == 16


# ---------------------------------------------------------- partial data


def test_no_input_children(run: Runner) -> None:
    seed_pair(run, do_link=False)
    status, report, _ = eff(run)
    entry = inv(report)
    assert status == 0
    assert entry["partial_reasons"] == ["no_input_children"]
    assert entry["dc_input_wh"] == 0
    assert entry["efficiency_bp"] is None
    assert site_row(report)["unlinked_solar_arrays"] == ["PV-01"]
    assert "unlinked_solar_arrays" in site_row(report)["flags"]


def test_no_dc_meter(run: Runner) -> None:
    seed_pair(run, dc_meter=False)
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["partial_reasons"] == ["no_input_meter"]
    assert inv(report)["input_assets"][0]["meters"] == []


def test_no_ac_meter(run: Runner) -> None:
    seed_pair(run, ac_meter=False)
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["partial_reasons"] == ["no_output_meter"]
    assert inv(report)["efficiency_bp"] == 0
    assert inv(report)["judged"] is False


def test_meters_without_readings(run: Runner) -> None:
    seed_pair(run, readings=False)
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["partial_reasons"] == [
        "coverage_gap",
        "no_input_intervals",
        "no_output_intervals",
    ]


def test_baseline_only_reading(run: Runner) -> None:
    seed_pair(run, readings=False)
    reading(run, "M-DC-INV-01", START, 0)
    reading(run, "M-AC-INV-01", START, 0)
    _, report, _ = eff(run)
    assert "no_input_intervals" in inv(report)["partial_reasons"]
    assert inv(report)["judged"] is False


def test_estimated_interval_partial(run: Runner) -> None:
    seed_pair(run, readings=False, ac_wh=5_000_000)
    reading(run, "M-DC-INV-01", START, 0)
    reading(run, "M-DC-INV-01", END, 10_000_000, quality="estimated")
    energy_series(run, "M-AC-INV-01", [(END, 5_000_000)])
    status, report, _ = eff(run)
    assert status == 0  # 50% but partial: warns, never breaches
    assert inv(report)["partial_reasons"] == ["estimated_or_reset_interval"]
    assert inv(report)["efficiency_bp"] == 5000
    assert inv(report)["breach"] is False


def test_estimated_baseline_partial(run: Runner) -> None:
    seed_pair(run, readings=False)
    reading(run, "M-DC-INV-01", START, 0, quality="estimated")
    reading(run, "M-DC-INV-01", END, 10_000_000)
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    _, report, _ = eff(run)
    assert inv(report)["partial_reasons"] == ["estimated_or_reset_interval"]


def test_reset_interval_partial(run: Runner) -> None:
    seed_pair(run, readings=False)
    reading(run, "M-DC-INV-01", START, 8_000_000)
    reading(run, "M-DC-INV-01", END, 10_000_000, reset=True)
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["dc_input_wh"] == 10_000_000  # new counter value
    assert inv(report)["partial_reasons"] == ["estimated_or_reset_interval"]


def test_spanning_interval_partial(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    series(run, "M-DC", [("2025-12-15T00:00:00Z", 0), (END, 10_000_000)])
    energy_series(run, "M-AC", [(END, 9_700_000)])
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["partial_reasons"] == ["spanning_interval"]
    assert inv(report)["dc_input_wh"] == 10_000_000


def test_coverage_gap_missing_tail(run: Runner) -> None:
    seed_pair(run, readings=False)
    energy_series(run, "M-DC-INV-01", [("2026-01-15T00:00:00Z", 5_000_000)])
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    status, report, _ = eff(run)
    assert status == 0
    entry = inv(report)
    assert entry["partial_reasons"] == ["coverage_gap"]
    assert entry["incomplete_assets"] == ["PV-01"]


def test_coverage_gap_missing_head(run: Runner) -> None:
    seed_pair(run, readings=False)
    series(run, "M-DC-INV-01", [("2026-01-10T00:00:00Z", 0), (END, 10_000_000)])
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    _, report, _ = eff(run)
    assert inv(report)["partial_reasons"] == ["coverage_gap"]
    assert inv(report)["incomplete_assets"] == ["PV-01"]


def test_coarse_intervals_still_cover(run: Runner) -> None:
    seed_pair(run, readings=False)
    mid = "2026-01-16T00:00:00Z"
    energy_series(run, "M-DC-INV-01", [(mid, 5_000_000), (END, 5_000_000)])
    energy_series(run, "M-AC-INV-01", [(mid, 4_850_000), (END, 4_850_000)])
    status, report, _ = eff(run)
    assert status == 0
    assert inv(report)["judged"] is True
    assert inv(report)["input_intervals"] == 2


# --------------------------------------------------------------- topology


def test_multiple_children_sum(run: Runner) -> None:
    seed_pair(run, dc_wh=6_000_000, ac_wh=9_700_000, pv_kw=70)
    add_asset(run, "PV-02", rated_kw=50)
    link(run, "LNK-02", "INV-01", "PV-02", kind="combiner_of")
    add_meter(run, "M-DC-02", asset="PV-02")
    energy_series(run, "M-DC-02", [(END, 4_000_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["input_rated_power_w"] == 120_000
    assert entry["dc_ac_ratio_bp"] == 12_000
    assert [c["asset"] for c in entry["input_assets"]] == ["PV-01", "PV-02"]
    assert entry["judged"] is True


def test_multiple_output_meters_sum(run: Runner) -> None:
    seed_pair(run, ac_wh=5_000_000)
    add_meter(run, "M-AC-02", asset="INV-01")
    energy_series(run, "M-AC-02", [(END, 4_700_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["ac_output_wh"] == 9_700_000
    assert entry["output_meters"] == ["M-AC-02", "M-AC-INV-01"]
    assert entry["judged"] is True


def test_duplicate_link_kinds_count_child_once(run: Runner) -> None:
    seed_pair(run)
    link(run, "LNK-DUP", "INV-01", "PV-01", kind="combiner_of")
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["input_rated_power_w"] == 120_000
    assert "duplicate_link_kinds" in entry["flags"]
    assert entry["input_assets"][0]["link_kinds"] == ["combiner_of", "string_of"] or set(
        entry["input_assets"][0]["link_kinds"]
    ) == {"string_of", "combiner_of"}
    assert entry["judged"] is True


def test_shared_input_asset_partial(run: Runner) -> None:
    seed_pair(run)
    add_asset(run, "INV-02", kind="inverter", rated_kw=100)
    link(run, "LNK-SHARE", "INV-02", "PV-01", kind="combiner_of")
    add_meter(run, "M-AC-INV-02", asset="INV-02")
    energy_series(run, "M-AC-INV-02", [(END, 9_700_000)])
    status, report, _ = eff(run)
    assert status == 0
    for code in ("INV-01", "INV-02"):
        assert inv(report, code)["partial_reasons"] == ["shared_input_asset"]
        assert inv(report, code)["judged"] is False


def test_link_starts_mid_window(run: Runner) -> None:
    seed_pair(run, readings=False, valid_from="2026-01-15")
    mid = "2026-01-15T00:00:00Z"
    energy_series(run, "M-DC-INV-01", [(mid, 4_000_000), (END, 6_000_000)])
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    status, report, _ = eff(run)
    assert status == 0
    entry = inv(report)
    assert entry["dc_input_wh"] == 6_000_000
    assert entry["input_intervals_outside_link_window"] == 1
    assert entry["partial_reasons"] == ["link_partial_window"]


def test_link_ends_mid_window(run: Runner) -> None:
    seed_pair(run, readings=False)
    mid = "2026-01-15T00:00:00Z"
    energy_series(run, "M-DC-INV-01", [(mid, 4_000_000), (END, 6_000_000)])
    energy_series(run, "M-AC-INV-01", [(END, 9_700_000)])
    assert run("topology", "unlink", "LNK-INV-01", "--valid-to", "2026-01-15")[0] == 0
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 4_000_000
    assert entry["input_intervals_outside_link_window"] == 1
    assert entry["partial_reasons"] == ["link_partial_window"]


def test_link_ending_after_window_still_judged(run: Runner) -> None:
    seed_pair(run)
    assert run("topology", "unlink", "LNK-INV-01", "--valid-to", "2026-02-15")[0] == 0
    _, report, _ = eff(run)
    assert inv(report)["judged"] is True
    assert inv(report)["partial_reasons"] == []


def test_link_outside_window_entirely(run: Runner) -> None:
    seed_pair(run, valid_from="2026-03-01")
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 0
    assert "link_partial_window" in entry["partial_reasons"]
    assert "no_input_intervals" in entry["partial_reasons"]


def test_non_solar_child_excluded(run: Runner) -> None:
    seed_pair(run, site_kind="hybrid")
    add_asset(run, "WT-01", kind="wind_turbine", rated_kw=50)
    link(run, "LNK-WT", "INV-01", "WT-01", kind="transformer_of")
    add_meter(run, "M-WT", asset="WT-01")
    energy_series(run, "M-WT", [(END, 3_000_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["excluded_inputs"] == [
        {
            "asset": "WT-01",
            "kind": "wind_turbine",
            "link_kind": "transformer_of",
            "reason": "not_solar_dc_input",
        }
    ]
    assert entry["judged"] is True


def test_aux_child_excluded(run: Runner) -> None:
    seed_pair(run)
    add_asset(run, "PV-02", rated_kw=10)
    link(run, "LNK-AUX", "INV-01", "PV-02", kind="aux_of")
    add_meter(run, "M-DC-02", asset="PV-02")
    energy_series(run, "M-DC-02", [(END, 1_000_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["excluded_inputs"][0]["link_kind"] == "aux_of"
    assert site_row(report)["unlinked_solar_arrays"] == ["PV-02"]


def test_nested_array_not_direct_input(run: Runner) -> None:
    # PV-02 strings under PV-01, not the inverter: not counted.
    seed_pair(run)
    add_asset(run, "PV-02", rated_kw=10)
    link(run, "LNK-NEST", "PV-01", "PV-02", kind="string_of")
    add_meter(run, "M-DC-02", asset="PV-02")
    energy_series(run, "M-DC-02", [(END, 1_000_000)])
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert site_row(report)["unlinked_solar_arrays"] == ["PV-02"]


def test_retired_dc_meter_still_counts(run: Runner) -> None:
    seed_pair(run)
    assert run("meter", "retire", "M-DC-INV-01")[0] == 0
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert entry["judged"] is True
    assert "retired_meter_present" in entry["flags"]


def test_retired_ac_meter_still_counts(run: Runner) -> None:
    seed_pair(run)
    assert run("meter", "retire", "M-AC-INV-01")[0] == 0
    _, report, _ = eff(run)
    assert inv(report)["ac_output_wh"] == 9_700_000
    assert "retired_meter_present" in inv(report)["flags"]


def test_charge_discharge_meters_ignored(run: Runner) -> None:
    seed_pair(run, site_kind="hybrid")
    add_asset(run, "BAT-01", kind="battery", rated_kw=50)
    add_meter(run, "M-CHG", kind="charge", asset="BAT-01")
    energy_series(run, "M-CHG", [(END, 2_000_000)])
    _, report, _ = eff(run)
    assert inv(report)["dc_input_wh"] == 10_000_000
    assert inv(report)["judged"] is True


# ------------------------------------------------------------ export/site


def test_export_capture_and_import(run: Runner) -> None:
    seed_pair(run)
    seed_export(run, export_wh=9_000_000, import_wh=500_000)
    _, report, _ = eff(run)
    row = site_row(report)
    assert row["export_wh"] == 9_000_000
    assert row["import_wh"] == 500_000
    assert row["export_capture_bp"] == bp(9_000_000, 9_700_000)
    assert row["export_minus_ac_wh"] == -700_000
    assert row["export_partial"] is False
    assert report["rollup"]["export_capture_bp"] == bp(9_000_000, 9_700_000)
    assert report["rollup"]["import_wh"] == 500_000


def test_export_above_ac_flagged(run: Runner) -> None:
    seed_pair(run)
    seed_export(run, export_wh=10_000_000)
    status, report, _ = eff(run)
    assert status == 0
    row = site_row(report)
    assert row["export_capture_bp"] == bp(10_000_000, 9_700_000)
    assert "export_above_ac_output" in row["flags"]


def test_no_export_meter(run: Runner) -> None:
    seed_pair(run)
    _, report, _ = eff(run)
    row = site_row(report)
    assert row["export_wh"] == 0
    assert row["export_capture_bp"] == 0
    assert row["export_partial_reasons"] == ["no_export_meter"]


def test_export_meter_without_readings(run: Runner) -> None:
    seed_pair(run)
    add_meter(run, "M-EXP-01", kind="export")
    _, report, _ = eff(run)
    assert site_row(report)["export_partial_reasons"] == [
        "coverage_gap",
        "no_export_intervals",
    ]


def test_estimated_export_partial(run: Runner) -> None:
    seed_pair(run)
    add_meter(run, "M-EXP-01", kind="export")
    reading(run, "M-EXP-01", START, 0)
    reading(run, "M-EXP-01", END, 9_000_000, quality="estimated")
    _, report, _ = eff(run)
    assert site_row(report)["export_partial_reasons"] == ["estimated_or_reset_interval"]
    assert site_row(report)["export_wh"] == 9_000_000


def test_spanning_export_partial(run: Runner) -> None:
    seed_pair(run)
    add_meter(run, "M-EXP-01", kind="export")
    series(run, "M-EXP-01", [("2025-12-15T00:00:00Z", 0), (END, 9_000_000)])
    _, report, _ = eff(run)
    assert site_row(report)["export_partial_reasons"] == ["spanning_interval"]


def test_multiple_export_meters_sum(run: Runner) -> None:
    seed_pair(run)
    seed_export(run, export_wh=5_000_000)
    add_meter(run, "M-EXP-02", kind="export")
    energy_series(run, "M-EXP-02", [(END, 4_000_000)])
    _, report, _ = eff(run)
    row = site_row(report)
    assert row["export_wh"] == 9_000_000
    assert row["export_meters"] == ["M-EXP-01", "M-EXP-02"]
    assert row["export_partial"] is False


def test_site_rollup_clean_vs_metered(run: Runner) -> None:
    seed_pair(run, dc_wh=10_000_000, ac_wh=9_700_000)
    # Second inverter partial (estimated DC) at 50%: metered
    # totals include it, clean totals must not.
    seed_pair(
        run,
        inv_code="INV-02",
        pv_code="PV-02",
        dc_wh=10_000_000,
        ac_wh=5_000_000,
        create_site=False,
        readings=False,
    )
    reading(run, "M-DC-INV-02", START, 0)
    reading(run, "M-DC-INV-02", END, 10_000_000, quality="estimated")
    energy_series(run, "M-AC-INV-02", [(END, 5_000_000)])
    status, report, _ = eff(run)
    assert status == 0
    row = site_row(report)
    assert row["inverters"] == 2
    assert row["judged_inverters"] == 1
    assert row["partial_inverters"] == 1
    assert row["dc_input_wh"] == 20_000_000
    assert row["efficiency_bp"] == bp(14_700_000, 20_000_000)
    assert row["clean_dc_input_wh"] == 10_000_000
    assert row["clean_efficiency_bp"] == 9700
    assert "partial_inverters_present" in row["flags"]
    assert report["rollup"]["clean_efficiency_bp"] == 9700


def test_site_filter(run: Runner) -> None:
    seed_pair(run, ac_wh=9_000_000)
    seed_pair(run, site="SITE-02", inv_code="INV-02", pv_code="PV-02", ac_wh=9_800_000)
    status, report, _ = eff(run, "--site", "SITE-02")
    assert status == 0
    assert [e["inverter"] for e in report["inverters"]] == ["INV-02"]
    assert [s["site"] for s in report["sites"]] == ["SITE-02"]
    status, report, _ = eff(run)
    assert status == 1
    assert report["rollup"]["sites"] == 2
    assert report["rollup"]["breaching_inverters"] == 1


def test_fleet_rollup_statistics(run: Runner) -> None:
    seed_pair(run, ac_wh=9_600_000)
    seed_pair(run, inv_code="INV-02", pv_code="PV-02", ac_wh=9_800_000, create_site=False)
    seed_pair(run, inv_code="INV-03", pv_code="PV-03", ac_wh=9_700_000, create_site=False)
    _, report, _ = eff(run)
    rollup = report["rollup"]
    assert rollup["mean_judged_efficiency_bp"] == 9700
    assert rollup["median_judged_efficiency_bp"] == 9700
    assert rollup["worst_inverter"] == "INV-01"
    assert rollup["worst_efficiency_bp"] == 9600
    assert [w["inverter"] for w in report["worst"]] == ["INV-01", "INV-03", "INV-02"]
    assert [w["rank"] for w in report["worst"]] == [1, 2, 3]


def test_worst_limit(run: Runner) -> None:
    seed_pair(run, ac_wh=9_600_000)
    seed_pair(run, inv_code="INV-02", pv_code="PV-02", ac_wh=9_800_000, create_site=False)
    _, report, _ = eff(run, "--worst", "1")
    assert len(report["worst"]) == 1
    assert report["worst"][0]["inverter"] == "INV-01"
    assert report["worst_limit"] == 1


def test_worst_tie_breaks_on_losses_then_code(run: Runner) -> None:
    # Same efficiency: bigger losses first, then code order.
    seed_pair(run, dc_wh=10_000_000, ac_wh=9_600_000)
    seed_pair(
        run,
        inv_code="INV-02",
        pv_code="PV-02",
        dc_wh=20_000_000,
        ac_wh=19_200_000,
        create_site=False,
    )
    seed_pair(
        run,
        inv_code="INV-03",
        pv_code="PV-03",
        dc_wh=10_000_000,
        ac_wh=9_600_000,
        create_site=False,
    )
    _, report, _ = eff(run)
    assert [w["inverter"] for w in report["worst"]] == ["INV-02", "INV-01", "INV-03"]


def test_breaches_sorted_worst_first(run: Runner) -> None:
    seed_pair(run, ac_wh=9_400_000)
    seed_pair(run, inv_code="INV-02", pv_code="PV-02", ac_wh=9_000_000, create_site=False)
    seed_pair(run, inv_code="INV-03", pv_code="PV-03", ac_wh=9_900_000, create_site=False)
    status, report, _ = eff(run)
    assert status == 1
    assert [b["inverter"] for b in report["breaches"]] == ["INV-02", "INV-01"]
    assert report["rollup"]["breaching_inverters"] == 2


# --------------------------------------------------------------- clipping


def seed_peak_day(
    run: Runner,
    *,
    dc_peak_wh: int = 120_000,
    ac_peak_wh: int = 100_000,
    dc_rest_wh: int = 1_000_000,
    ac_rest_wh: int = 970_000,
) -> None:
    """One day: a peak hour, then 23 quiet hours in one interval."""
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    energy_series(
        run,
        "M-DC",
        [("2026-01-01T01:00:00Z", dc_peak_wh), ("2026-01-02T00:00:00Z", dc_rest_wh)],
    )
    energy_series(
        run,
        "M-AC",
        [("2026-01-01T01:00:00Z", ac_peak_wh), ("2026-01-02T00:00:00Z", ac_rest_wh)],
    )


def test_clipping_suspect_peak_hour(run: Runner) -> None:
    seed_peak_day(run)
    status, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["judged"] is True
    assert entry["clipping_suspect"] is True
    assert entry["at_rating_windows"] == 1
    assert entry["at_rating_seconds"] == 3600
    assert entry["at_rating_energy_wh"] == 100_000
    assert entry["peak_loading_bp"] == 10_000
    assert entry["peak_avg_power_w"] == 100_000
    assert entry["dc_above_ac_capacity_wh"] == 20_000
    assert entry["dc_above_ac_capacity_share_bp"] == bp(20_000, 1_120_000)
    assert entry["clipping_loss_wh"] is None
    assert "clipping_suspect" in entry["flags"]
    assert report["clipping"][0]["inverter"] == "INV-01"
    assert status == 0
    _, _, text = run(
        "inverter",
        "efficiency",
        "--from",
        "2026-01-01",
        "--to",
        "2026-01-02",
        as_json=False,
    )
    assert "clipping-suspect INV-01" in text
    assert "upper bound, not a measured loss" in text


def test_clipping_threshold_exact(run: Runner) -> None:
    # 99 kWh in the peak hour is exactly 9900 bp of 100 kW rated.
    seed_peak_day(run, ac_peak_wh=99_000, dc_peak_wh=102_000)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    assert inv(report)["at_rating_windows"] == 1
    assert inv(report)["peak_loading_bp"] == 9900


def test_just_below_clip_threshold(run: Runner) -> None:
    seed_peak_day(run, ac_peak_wh=98_999, dc_peak_wh=102_000)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["at_rating_windows"] == 0
    assert entry["clipping_suspect"] is False
    assert entry["peak_loading_bp"] == 9900  # rounds up, exact is below
    assert report["clipping"] == []


def test_clip_threshold_option(run: Runner) -> None:
    seed_peak_day(run, ac_peak_wh=95_000, dc_peak_wh=98_000)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    assert inv(report)["clipping_suspect"] is False
    _, report, _ = eff(run, "--clip-threshold-bp", "9500", frm="2026-01-01", to="2026-01-02")
    assert inv(report)["clipping_suspect"] is True
    assert report["clip_threshold_bp"] == 9500


def test_dc_below_capacity_no_excess(run: Runner) -> None:
    seed_peak_day(run, dc_peak_wh=90_000, ac_peak_wh=87_300)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["dc_above_ac_capacity_wh"] == 0
    assert entry["dc_above_ac_capacity_share_bp"] == 0
    assert entry["clipping_suspect"] is False


def test_output_above_rating_peak(run: Runner) -> None:
    seed_peak_day(run, dc_peak_wh=130_000, ac_peak_wh=110_000)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["peak_loading_bp"] == 11_000
    assert entry["peak_avg_power_w"] == 110_000
    assert entry["dc_above_ac_capacity_wh"] == 30_000
    assert entry["at_rating_share_bp"] == bp(110_000, 1_080_000)


def test_estimated_peak_excluded_from_clipping(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    energy_series(
        run,
        "M-DC",
        [("2026-01-01T01:00:00Z", 120_000), ("2026-01-02T00:00:00Z", 230_000)],
    )
    reading(run, "M-AC", START, 0)
    reading(run, "M-AC", "2026-01-01T01:00:00Z", 100_000, quality="estimated")
    reading(run, "M-AC", "2026-01-02T00:00:00Z", 323_100)
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["partial"] is True
    assert entry["at_rating_windows"] == 0
    # The following interval is partial too: its prior reading
    # is the estimated one, so no clean AC window remains.
    assert entry["clean_ac_output_wh"] == 0
    # The clean DC peak still counts toward exposure.
    assert entry["dc_above_ac_capacity_wh"] == 20_000


def test_spanning_peak_excluded_from_clipping(run: Runner) -> None:
    add_site(run)
    add_asset(run, "PV-01", rated_kw=120)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    series(
        run,
        "M-DC",
        [
            ("2025-12-31T23:00:00Z", 0),
            ("2026-01-01T01:00:00Z", 240_000),
            ("2026-01-02T00:00:00Z", 470_000),
        ],
    )
    series(
        run,
        "M-AC",
        [
            ("2025-12-31T23:00:00Z", 0),
            ("2026-01-01T01:00:00Z", 200_000),
            ("2026-01-02T00:00:00Z", 423_100),
        ],
    )
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    assert entry["partial_reasons"] == ["spanning_interval"]
    assert entry["at_rating_windows"] == 0
    assert entry["dc_above_ac_capacity_wh"] == 0
    assert entry["input_windows"] == 1


def test_unaligned_input_windows_flagged(run: Runner) -> None:
    seed_pair(run, dc_wh=6_000_000, ac_wh=9_700_000, pv_kw=70)
    add_asset(run, "PV-02", rated_kw=50)
    link(run, "LNK-02", "INV-01", "PV-02", kind="combiner_of")
    add_meter(run, "M-DC-02", asset="PV-02")
    mid = "2026-01-16T00:00:00Z"
    energy_series(run, "M-DC-02", [(mid, 2_000_000), (END, 2_000_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["dc_input_wh"] == 10_000_000
    assert "unaligned_input_windows" in entry["flags"]
    assert entry["judged"] is True


def test_aligned_input_windows_not_flagged(run: Runner) -> None:
    seed_pair(run, dc_wh=6_000_000, ac_wh=9_700_000, pv_kw=70)
    add_asset(run, "PV-02", rated_kw=50)
    link(run, "LNK-02", "INV-01", "PV-02", kind="combiner_of")
    add_meter(run, "M-DC-02", asset="PV-02")
    energy_series(run, "M-DC-02", [(END, 4_000_000)])
    _, report, _ = eff(run)
    assert "unaligned_input_windows" not in inv(report)["flags"]


def test_unaligned_output_windows_flagged(run: Runner) -> None:
    seed_pair(run, ac_wh=5_000_000)
    add_meter(run, "M-AC-02", asset="INV-01")
    mid = "2026-01-16T00:00:00Z"
    energy_series(run, "M-AC-02", [(mid, 2_350_000), (END, 2_350_000)])
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["ac_output_wh"] == 9_700_000
    assert "unaligned_output_windows" in entry["flags"]


def test_monthly_window_no_clipping_signal(run: Runner) -> None:
    # One monthly interval averages far below rating even though
    # the DC/AC ratio is 1.2: no suspect window is invented.
    seed_pair(run)
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["input_windows"] == 1
    assert entry["output_windows"] == 1
    assert entry["clipping_suspect"] is False
    assert entry["dc_above_ac_capacity_wh"] == 0
    assert entry["peak_loading_bp"] == bp(9_700_000 * 3600, 100_000 * 31 * 86_400)


def test_clipping_rollup_across_sites(run: Runner) -> None:
    seed_peak_day(run)
    seed_pair(run, site="SITE-02", inv_code="INV-02", pv_code="PV-02")
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    assert report["rollup"]["clipping_suspect_inverters"] == 1
    assert report["rollup"]["at_rating_windows"] == 1
    assert report["rollup"]["dc_above_ac_capacity_wh"] == 20_000
    assert site_row(report)["clipping_suspect_inverters"] == 1
    assert site_row(report, "SITE-02")["clipping_suspect_inverters"] == 0


# ------------------------------------------------------------------- text


def test_text_output(run: Runner) -> None:
    seed_pair(run, ac_wh=9_000_000)
    seed_pair(run, inv_code="INV-02", pv_code="PV-02", dc_meter=False, create_site=False)
    seed_export(run)
    status, _, text = run("inverter", "efficiency", "--from", FROM, "--to", TO, as_json=False)
    assert status == 1
    assert "fleet inverter efficiency 2026-01-01 to 2026-02-01" in text
    assert "ATTENTION REQUIRED" in text
    assert "INV-01" in text
    assert "90.00%" in text
    assert "breach INV-01 at SITE-01" in text
    assert "worst #1 INV-01" in text
    assert "insufficient INV-02 at SITE-01: no_input_meter" in text
    assert "export capture" in text


def test_text_site_scope(run: Runner) -> None:
    seed_pair(run)
    _, _, text = run(
        "inverter",
        "efficiency",
        "--from",
        FROM,
        "--to",
        TO,
        "--site",
        "SITE-01",
        as_json=False,
    )
    assert text.startswith("SITE-01 inverter efficiency")


# -------------------------------------------------------------- generated


@pytest.mark.parametrize("seed", range(8))
def test_generated_fleet_oracle(run: Runner, seed: int) -> None:
    rng = random.Random(20_260_101 + seed)
    add_site(run, "SITE-01")
    add_site(run, "SITE-02")
    expected: list[tuple[str, int, int]] = []
    for index in range(6):
        site = "SITE-01" if index % 2 == 0 else "SITE-02"
        dc_wh = rng.randrange(1_000_000, 20_000_001, 1000)
        eff_bp = rng.randrange(8800, 10_201)
        ac_wh = dc_wh * eff_bp // 10_000
        seed_pair(
            run,
            site=site,
            inv_code=f"INV-{index:02d}",
            pv_code=f"PV-{index:02d}",
            dc_wh=dc_wh,
            ac_wh=ac_wh,
            create_site=False,
        )
        expected.append((f"INV-{index:02d}", dc_wh, ac_wh))
    status, report, _ = eff(run)
    breaches = [code for code, dc, ac in expected if ac * 10_000 < 9500 * dc]
    assert status == (1 if breaches else 0)
    assert report["rollup"]["judged_inverters"] == 6
    assert report["rollup"]["dc_input_wh"] == sum(dc for _, dc, _ in expected)
    assert report["rollup"]["ac_output_wh"] == sum(ac for _, _, ac in expected)
    assert report["rollup"]["clean_efficiency_bp"] == bp(
        sum(ac for _, _, ac in expected), sum(dc for _, dc, _ in expected)
    )
    assert sorted(b["inverter"] for b in report["breaches"]) == sorted(breaches)
    for code, dc, ac in expected:
        entry = inv(report, code)
        assert entry["efficiency_bp"] == bp(ac, dc)
        assert entry["losses_wh"] == dc - ac
        assert entry["breach"] is (code in breaches)
    # Worst ranking: exact efficiency, then larger losses first.
    ranked = sorted(
        expected,
        key=lambda item: (Fraction(item[2], item[1]), -(item[1] - item[2]), item[0]),
    )
    assert [w["inverter"] for w in report["worst"]] == [code for code, _, _ in ranked]
    for site in ("SITE-01", "SITE-02"):
        members = [item for i, item in enumerate(expected) if (i % 2 == 0) == (site == "SITE-01")]
        row = site_row(report, site)
        assert row["dc_input_wh"] == sum(dc for _, dc, _ in members)
        assert row["clean_efficiency_bp"] == bp(
            sum(ac for _, _, ac in members), sum(dc for _, dc, _ in members)
        )


@pytest.mark.parametrize("seed", range(6))
def test_generated_hourly_clipping_oracle(run: Runner, seed: int) -> None:
    rng = random.Random(99_001 + seed)
    add_site(run)
    add_asset(run, "PV-01", rated_kw=150)
    add_asset(run, "INV-01", kind="inverter", rated_kw=100)
    link(run, "LNK-01", "INV-01", "PV-01")
    add_meter(run, "M-DC", asset="PV-01")
    add_meter(run, "M-AC", asset="INV-01")
    dc_hours = [rng.randrange(0, 150_001, 1000) for _ in range(24)]
    ac_hours = [min(dc * 97 // 100, 100_000) for dc in dc_hours]
    ends = [f"2026-01-01T{hour:02d}:00:00Z" for hour in range(1, 24)]
    ends.append("2026-01-02T00:00:00Z")
    energy_series(run, "M-DC", list(zip(ends, dc_hours, strict=True)))
    energy_series(run, "M-AC", list(zip(ends, ac_hours, strict=True)))
    _, report, _ = eff(run, frm="2026-01-01", to="2026-01-02")
    entry = inv(report)
    suspect = [ac for ac in ac_hours if ac * 10_000 >= 9900 * 100_000]
    assert entry["judged"] is True
    assert entry["dc_input_wh"] == sum(dc_hours)
    assert entry["ac_output_wh"] == sum(ac_hours)
    assert entry["efficiency_bp"] == bp(sum(ac_hours), sum(dc_hours))
    assert entry["at_rating_windows"] == len(suspect)
    assert entry["at_rating_seconds"] == 3600 * len(suspect)
    assert entry["at_rating_energy_wh"] == sum(suspect)
    assert entry["dc_above_ac_capacity_wh"] == sum(max(dc - 100_000, 0) for dc in dc_hours)
    assert entry["peak_loading_bp"] == bp(max(ac_hours), 100_000)
    assert entry["clipping_suspect"] is bool(suspect)


@pytest.mark.parametrize(
    ("dc_wh", "ac_wh"),
    [
        (1_000_000, 999_999),
        (7_777_000, 7_111_000),
        (123_456_000, 120_000_000),
        (5_000, 4_999),
        (999_000, 1_001_000),
    ],
)
def test_generated_efficiency_values(run: Runner, dc_wh: int, ac_wh: int) -> None:
    seed_pair(run, dc_wh=dc_wh, ac_wh=ac_wh)
    _, report, _ = eff(run)
    entry = inv(report)
    assert entry["efficiency_bp"] == bp(ac_wh, dc_wh)
    assert entry["loss_bp"] == bp(dc_wh - ac_wh, dc_wh)
    assert entry["breach"] is (ac_wh * 10_000 < 9500 * dc_wh)
