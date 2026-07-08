"""The site_closed guard lives once in sites.check_site_open.

Round 126 consolidated the decommissioned-site check restated in
35 register guards; the message, stable code and the CLI paths
that reach it are pinned here.
"""

from __future__ import annotations

import pytest

from solvara.errors import ConflictError
from solvara.sites import check_site_open
from tests.conftest import Runner, err, ok


@pytest.mark.parametrize("status", ["planned", "commissioning", "operating", "suspended", None, ""])
def test_check_site_open_passes_open_statuses(status: object) -> None:
    check_site_open(status, "SITE-01")


def test_check_site_open_refuses_decommissioned() -> None:
    with pytest.raises(ConflictError) as caught:
        check_site_open("decommissioned", "SITE-01")
    assert caught.value.code == "site_closed"
    assert caught.value.message == "site SITE-01 is decommissioned"
    assert caught.value.exit_status == 1


def decommission_seeded_site(run: Runner) -> None:
    # A fresh site decommissions directly from planned; the seeded
    # site cannot, while its assets are still operating.
    ok(run, "site add SITE-02 --name ClosedField --kind solar --grid-limit-kw 100")
    ok(run, "site status SITE-02 decommissioned")


def test_asset_add_on_decommissioned_site_is_site_closed(seeded: Runner) -> None:
    decommission_seeded_site(seeded)
    code = err(
        seeded,
        "asset add PV-02 --site SITE-02 --kind solar_array" " --name Array2 --rated-kw 100",
    )
    assert code == "site_closed"


def test_forecast_add_on_decommissioned_site_is_site_closed(
    seeded: Runner,
) -> None:
    decommission_seeded_site(seeded)
    status, payload, _ = seeded(
        "forecast",
        "add",
        "FC-01",
        "--site",
        "SITE-02",
        "--source",
        "model-a",
        "--issued-at",
        "2026-12-31T00:00:00Z",
        "--valid-from",
        "2027-01-01T00:00:00Z",
        "--valid-to",
        "2027-01-02T00:00:00Z",
        "--expected-kwh",
        "100",
    )
    assert status == 1
    assert payload["error"] == "site_closed"  # type: ignore[index]


def test_weather_station_on_decommissioned_site_is_site_closed(
    seeded: Runner,
) -> None:
    decommission_seeded_site(seeded)
    code = err(seeded, "weather station-add WS-02 --site SITE-02 --kind combined")
    assert code == "site_closed"
