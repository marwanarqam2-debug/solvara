"""Solar canopies and bays: geometry bands, dimensions, chargers."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

CANOPY = (
    "scpcanopy add {code} --site {site} --name {name} --structure {structure}"
    " --bay-capacity {bays} --canopy-area-m2 {area} --capacity-kw {capacity}"
    " --clearance-m {clearance} --tilt-deg {tilt} --azimuth-deg {azimuth}"
    " --snow-load-pa {snow} --wind-load-pa {wind} --drainage {drainage}"
    "{commissioned}"
)
BAY = (
    "scpbay add {code} --canopy {canopy} --bay-number {number} --kind {kind}"
    " --width-m {width} --length-m {length}{charger}"
)


def _canopy_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "CAN-01",
        "site": "SITE-01",
        "name": "NorthCanopy",
        "structure": "double_post",
        "bays": "40",
        "area": "1000",
        "capacity": "180",
        "clearance": "3.2",
        "tilt": "8",
        "azimuth": "180",
        "snow": "1000",
        "wind": "800",
        "drainage": "rain_garden",
        "commissioned": " --commissioned-on 2026-01-01",
    }
    fields.update(over)
    return fields


def add_canopy(run: Runner, code: str = "CAN-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CANOPY.format(**_canopy_fields(code=code, **over)))["scp_canopy"]


def active_canopy(run: Runner, code: str = "CAN-01", **over: str) -> None:
    add_canopy(run, code=code, **over)
    ok(run, f"scpcanopy status {code} active")


def _bay_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "BAY-01",
        "canopy": "CAN-01",
        "number": "1",
        "kind": "ev",
        "width": "2.5",
        "length": "5",
        "charger": " --charger-power-kw 22",
    }
    fields.update(over)
    return fields


def add_bay(run: Runner, code: str = "BAY-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, BAY.format(**_bay_fields(code=code, **over)))["scp_bay"]


def operating_canopy(run: Runner) -> None:
    active_canopy(run)
    add_bay(run)
    add_bay(run, code="BAY-02", number="2", kind="standard", charger="")


def test_canopy_derivations_from_geometry(seeded: Runner) -> None:
    canopy = add_canopy(seeded)
    assert canopy["status"] == "draft" and canopy["site"] == "SITE-01"
    assert canopy["density_w_m2"] == 180
    assert canopy["area_per_bay_m2"] == 25
    assert canopy["capacity_per_bay_w"] == 4500
    assert canopy["bays"] == 0 and canopy["bay_fill_bp"] == 0
    assert canopy["solar_share_bp"] is None
    # 1000 Pa over 1000 m2 is 100 tonnes of snow equivalent.
    assert canopy["snow_load_kg"] == 100_000
    listed = ok(seeded, "scpcanopy list --site SITE-01 --structure double_post")
    assert [row["code"] for row in listed["scp_canopies"]] == ["CAN-01"]
    assert err(seeded, "scpcanopy show CAN-99") == "scp_canopy_not_found"


def test_canopy_geometry_bands(seeded: Runner) -> None:
    # 300 kW over 1000 m2 is 300 W/m2, beyond module density.
    assert err(seeded, CANOPY.format(**_canopy_fields(capacity="300"))) == (
        "scp_density_out_of_band"
    )
    assert err(seeded, CANOPY.format(**_canopy_fields(capacity="50"))) == (
        "scp_density_out_of_band"
    )
    # 1000 m2 over 10 bays is 100 m2 a bay, not parking.
    assert err(seeded, CANOPY.format(**_canopy_fields(bays="10"))) == (
        "scp_area_per_bay_out_of_band"
    )
    assert err(seeded, CANOPY.format(**_canopy_fields(clearance="2"))) == (
        "scp_clearance_out_of_band"
    )
    assert err(seeded, CANOPY.format(**_canopy_fields(clearance="7"))) == (
        "scp_clearance_out_of_band"
    )
    assert err(seeded, CANOPY.format(**_canopy_fields(tilt="40"))) == "scp_tilt_too_steep"
    assert err(seeded, CANOPY.format(**_canopy_fields(azimuth="360"))) == ("scp_azimuth_range")
    assert err(seeded, CANOPY.format(**_canopy_fields(snow="100"))) == ("scp_snow_load_out_of_band")
    assert err(seeded, CANOPY.format(**_canopy_fields(wind="4000"))) == (
        "scp_wind_load_out_of_band"
    )


def test_canopy_activation_and_retirement_guards(seeded: Runner) -> None:
    add_canopy(seeded, commissioned="")
    assert err(seeded, "scpcanopy status CAN-01 active") == "scp_canopy_not_commissioned"
    active_canopy(seeded, code="CAN-02")
    add_bay(seeded, canopy="CAN-02")
    # An available bay blocks canopy retirement.
    assert err(seeded, "scpcanopy status CAN-02 retired") == "scp_canopy_bays_available"
    ok(seeded, "scpbay status BAY-01 retired")
    ok(seeded, "scpcanopy status CAN-02 retired")
    assert err(seeded, "scpcanopy status CAN-02 active") != ""
    assert (
        err(seeded, BAY.format(**_bay_fields(code="BAY-09", canopy="CAN-02", number="9")))
        == "scp_canopy_retired"
    )


def test_bay_dimensions_and_charger_rules(seeded: Runner) -> None:
    active_canopy(seeded)
    bay = add_bay(seeded)
    assert bay["area_milli_m2"] == 12_500
    assert bay["canopy_capacity_share_w"] == 4500
    assert bay["sessions"] == 0 and bay["solar_share_bp"] is None
    # Accessible bays are wider than 2.5 m.
    assert (
        err(
            seeded,
            BAY.format(**_bay_fields(code="BAY-02", number="2", kind="accessible", charger="")),
        )
        == "scp_bay_too_narrow"
    )
    # Loading bays are longer than 5 m.
    assert (
        err(
            seeded,
            BAY.format(
                **_bay_fields(code="BAY-02", number="2", kind="loading", width="3.5", charger="")
            ),
        )
        == "scp_bay_too_short"
    )
    assert (
        err(seeded, BAY.format(**_bay_fields(code="BAY-02", number="2", width="7")))
        == "scp_bay_too_large"
    )
    # 15 kW is not a standard parking-post rating.
    assert (
        err(
            seeded,
            BAY.format(**_bay_fields(code="BAY-02", number="2", charger=" --charger-power-kw 15")),
        )
        == "scp_charger_rating_unknown"
    )
    assert (
        err(
            seeded,
            BAY.format(**_bay_fields(code="BAY-02", number="2", kind="standard")),
        )
        == "scp_charger_on_plain_bay"
    )
    listed = ok(seeded, "scpbay list --canopy CAN-01 --kind ev")
    assert [row["code"] for row in listed["scp_bays"]] == ["BAY-01"]


def test_bay_number_capacity_and_reuse(seeded: Runner) -> None:
    active_canopy(seeded, bays="2", area="50", capacity="9")
    add_bay(seeded)
    assert err(seeded, BAY.format(**_bay_fields(code="BAY-02"))) == "scp_bay_number_taken"
    assert (
        err(seeded, BAY.format(**_bay_fields(code="BAY-02", number="3")))
        == "scp_bay_number_above_capacity"
    )
    add_bay(seeded, code="BAY-02", number="2", kind="standard", charger="")
    # Retiring frees the number for a replacement bay.
    ok(seeded, "scpbay status BAY-02 retired")
    add_bay(seeded, code="BAY-03", number="2", kind="family", width="2.8", charger="")
    canopy = ok(seeded, "scpcanopy show CAN-01")["scp_canopy"]
    assert canopy["bays"] == 2 and canopy["available_bays"] == 2
    assert canopy["ev_bays"] == 1 and canopy["charger_power_w"] == 22_000
    assert canopy["bay_fill_bp"] == 10_000
