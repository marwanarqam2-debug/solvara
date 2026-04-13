"""Remaining stale/trailing report windows at the calendar floor.

Round 114 moved the dlr/avnx/brec/ldts/ofl reports onto
``validity.trailing_bound``; thirteen more reports still subtracted
their stale window (14 to 366 days) with raw ``timedelta``
arithmetic, so an as-of day in January of year 1 raised
``OverflowError`` out of the CLI. They now share the same bound:
the empty string when the bound precedes the calendar, which sorts
before every ISO day and keeps ``recorded < bound`` (never stale),
``starts_on <= bound`` (not yet old enough to be stale-gated) and
``closed_on >= bound`` (inside the trailing window) all exact.
The go account report also capped its forward expiry-warning
horizon, which overflowed at 9999-12-31.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from solvara import (
    decom_reports,
    fwm_reports,
    glith_reports,
    go_statements,
    gtes_reports,
    hxt_reports,
    oss_reports,
    phc_reports,
    pvre_reports,
    scp_reports,
    sdt_reports,
    tlag_reports,
    wec_survival,
)
from solvara.render import Payload
from solvara.store import Store
from tests.conftest import Runner

Report = Callable[..., Payload]

REPORTS: tuple[tuple[str, Report, str], ...] = (
    ("decom", decom_reports.portfolio_report, "program_count"),
    ("fwm", fwm_reports.unit_report, "unit_count"),
    ("glith", glith_reports.brine_report, "field_count"),
    ("go", go_statements.account_report, "account_count"),
    ("gtes", gtes_reports.unit_report, "unit_count"),
    ("hxt", hxt_reports.terminal_report, "terminal_count"),
    ("oss", oss_reports.substation_report, "substation_count"),
    ("phc", phc_reports.cavern_report, "cavern_count"),
    ("pvre", pvre_reports.plant_report, "plant_count"),
    ("scp", scp_reports.canopy_report, "canopy_count"),
    ("sdt", sdt_reports.plant_report, "plant_count"),
    ("tlag", tlag_reports.lagoon_report, "lagoon_count"),
    ("wec", wec_survival.device_report, "device_count"),
)


@pytest.mark.parametrize(("name", "report", "count_key"), REPORTS)
@pytest.mark.parametrize("as_of", ["0001-01-01", "0001-01-15", "0001-06-01", "9999-12-31"])
def test_stale_reports_at_calendar_ends(
    tmp_path: Path, name: str, report: Report, count_key: str, as_of: str
) -> None:
    with Store(tmp_path / f"{name}.db") as store:
        store.migrate()
        payload = report(store, as_of=as_of)
    assert payload["as_of"] == as_of, name
    assert payload[count_key] == 0, name
    assert payload["concern_count"] == 0, name


def test_decom_report_cli_at_calendar_floor(run: Runner) -> None:
    status, payload, _ = run("decomprog", "report", "--as-of", "0001-01-01")
    assert status == 0
    report = payload["decom_portfolio_report"]  # type: ignore[index]
    assert report["as_of"] == "0001-01-01" and report["program_count"] == 0
