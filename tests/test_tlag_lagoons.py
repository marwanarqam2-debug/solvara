"""Tidal lagoons, turbines and sluices: envelope, bands, gates."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

LAGOON = (
    "tlaglagoon add {code} --site SITE-01 --name SevernLagoon"
    " --basin-area-km2 {area} --wall-length-m {wall}"
    " --mean-range-m {range} --min-level-m {min_level}"
    " --max-level-m {max_level} --grid-export-cap-kw {cap}"
    " --design-annual-kwh {design} --target-operating-on {target}{consent}"
)
TURBINE = (
    "tlagturbine add {code} --lagoon {lagoon} --kind {kind}"
    " --rated-kw {rated} --runner-m {runner} --min-head-m {min_head}"
    " --rated-head-m {rated_head} --max-head-m {max_head}"
)
SLUICE = (
    "tlagsluice add {code} --lagoon {lagoon} --kind {kind}"
    " --width-m {width} --sill-level-m {sill} --discharge-m3s {discharge}"
)


def _lagoon_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "LAG-01",
        "area": "2",
        "wall": "3000",
        "range": "7",
        "min_level": "1",
        "max_level": "8",
        "cap": "20000",
        "design": "40000000",
        "target": "2026-06-01",
        "consent": " --consent-ref CONSENT-9",
    }
    fields.update(over)
    return fields


def add_lagoon(run: Runner, code: str = "LAG-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LAGOON.format(**_lagoon_fields(code=code, **over)))["tlag_lagoon"]


def _turbine_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "lagoon": "LAG-01",
        "kind": "bulb",
        "rated": "5000",
        "runner": "7.5",
        "min_head": "2",
        "rated_head": "5",
        "max_head": "7",
    }
    fields.update(over)
    return fields


def add_turbine(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TURBINE.format(**_turbine_fields(code, **over)))["tlag_turbine"]


def _sluice_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "lagoon": "LAG-01",
        "kind": "sluice",
        "width": "15",
        "sill": "1",
        "discharge": "250",
    }
    fields.update(over)
    return fields


def add_sluice(run: Runner, code: str, **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SLUICE.format(**_sluice_fields(code, **over)))["tlag_sluice"]


def fleet(run: Runner) -> None:
    """Four 5 MW bulb turbines and three 250 m3/s sluices, active."""
    add_lagoon(run)
    for index in range(1, 5):
        add_turbine(run, f"TUR-{index:02d}")
    for index in range(1, 4):
        add_sluice(run, f"SLU-{index:02d}")
        ok(run, f"tlagsluice status SLU-{index:02d} active")


def operating_lagoon(run: Runner) -> None:
    fleet(run)
    ok(run, "tlaglagoon status LAG-01 approved --on 2026-03-01", actor="consent.lead")
    for index in range(1, 5):
        ok(
            run,
            f"tlagturbine status TUR-{index:02d} installed --on 2026-03-10",
            actor="build.lead",
        )
        ok(
            run,
            f"tlagturbine status TUR-{index:02d} commissioned --on 2026-04-10",
            actor="build.lead",
        )
    ok(run, "tlaglagoon status LAG-01 operating --on 2026-05-01", actor="consent.lead")


def test_lagoon_derivations_from_fleet(seeded: Runner) -> None:
    fleet(seeded)
    lagoon = ok(seeded, "tlaglagoon show LAG-01")["tlag_lagoon"]
    assert lagoon["status"] == "draft" and lagoon["site"] == "SITE-01"
    assert lagoon["level_span_milli_m"] == 7000
    assert lagoon["prism_volume_m3"] == 14_000_000
    assert lagoon["theoretical_cycle_wh"] == 136_863_125
    assert lagoon["theoretical_annual_wh"] == 96_488_503_125
    assert lagoon["design_share_of_theoretical_bp"] == 4146
    assert lagoon["turbines"] == 4 and lagoon["turbine_capacity_w"] == 20_000_000
    assert lagoon["grid_headroom_w"] == 0 and lagoon["grid_claimed_bp"] == 10000
    assert lagoon["active_sluices"] == 3
    assert lagoon["active_discharge_milli_m3s"] == 750_000
    assert lagoon["exchange_seconds"] == 18_667
    assert lagoon["design_cf_bp"] == 2283
    listed = ok(seeded, "tlaglagoon list --site SITE-01 --status draft")
    assert [row["code"] for row in listed["tlag_lagoons"]] == ["LAG-01"]
    assert err(seeded, "tlaglagoon show LAG-99") == "tlag_lagoon_not_found"
    turbines = ok(seeded, "tlagturbine list --lagoon LAG-01 --kind bulb")
    assert [row["code"] for row in turbines["tlag_turbines"]] == [
        "TUR-01",
        "TUR-02",
        "TUR-03",
        "TUR-04",
    ]


def test_lagoon_envelope_guards(seeded: Runner) -> None:
    cases = [
        ({"range": "0.5"}, "tlag_range_out_of_band"),
        ({"range": "16", "max_level": "17"}, "tlag_range_out_of_band"),
        ({"max_level": "7"}, "tlag_level_band_below_range"),
        # 20 MW cap carries at most 175,200,000 kWh in a year.
        ({"design": "175200001"}, "tlag_design_above_grid_cap"),
        # Basin physics caps a year of cycles near 96.5 GWh.
        ({"design": "100000000"}, "tlag_design_above_physics"),
    ]
    for over, code in cases:
        assert err(seeded, LAGOON.format(**_lagoon_fields(**over))) == code


def test_turbine_head_band_and_grid_cap(seeded: Runner) -> None:
    add_lagoon(seeded)
    turbine = add_turbine(seeded, "TUR-01")
    assert turbine["head_band_milli_m"] == 5000
    assert turbine["specific_power_milli_w_m2"] == 113_176_836
    cases = [
        ({"rated_head": "2"}, "tlag_bad_head_band"),
        ({"max_head": "8"}, "tlag_head_above_span"),
    ]
    for over, code in cases:
        fields = _turbine_fields("TUR-02", **over)
        assert err(seeded, TURBINE.format(**fields)) == code
    for code in ("TUR-02", "TUR-03", "TUR-04"):
        add_turbine(seeded, code)
    fields = _turbine_fields("TUR-05")
    assert err(seeded, TURBINE.format(**fields)) == "tlag_fleet_above_grid_cap"


def test_sluice_discharge_and_sill_rules(seeded: Runner) -> None:
    add_lagoon(seeded)
    sluice = add_sluice(seeded, "SLU-01")
    assert sluice["sill_above_min_milli_m"] == 0
    assert sluice["counts_toward_exchange"] is False
    ok(seeded, "tlagsluice status SLU-01 active")
    shown = ok(seeded, "tlagsluice show SLU-01")["tlag_sluice"]
    assert shown["counts_toward_exchange"] is True
    cases = [
        ({"discharge": "0"}, "tlag_sluice_no_discharge"),
        ({"kind": "fish_pass"}, "tlag_pass_discharge_claim"),
        ({"sill": "0.5"}, "tlag_sill_outside_band"),
        ({"sill": "9"}, "tlag_sill_outside_band"),
    ]
    for over, code in cases:
        fields = _sluice_fields("SLU-02", **over)
        assert err(seeded, SLUICE.format(**fields)) == code
    add_sluice(seeded, "FISH-01", kind="fish_pass", width="3", discharge="0")
    lagoon = ok(seeded, "tlaglagoon show LAG-01")["tlag_lagoon"]
    assert lagoon["active_discharge_milli_m3s"] == 250_000


def test_approval_needs_consent_turbines_and_exchange(seeded: Runner) -> None:
    add_lagoon(seeded, consent="")
    assert (
        err(
            seeded,
            "tlaglagoon status LAG-01 approved --on 2026-03-01",
            actor="consent.lead",
        )
        == "tlag_consent_ref_missing"
    )


def test_approval_exchange_gate_and_second_person(seeded: Runner) -> None:
    add_lagoon(seeded)
    add_turbine(seeded, "TUR-01")
    # One 250 m3/s sluice needs 56,000 s for the prism: too slow.
    add_sluice(seeded, "SLU-01")
    ok(seeded, "tlagsluice status SLU-01 active")
    assert (
        err(
            seeded,
            "tlaglagoon status LAG-01 approved --on 2026-03-01",
            actor="consent.lead",
        )
        == "tlag_prism_exchange_too_slow"
    )
    for code in ("SLU-02", "SLU-03"):
        add_sluice(seeded, code)
        ok(seeded, f"tlagsluice status {code} active")
    # The creator may not approve their own lagoon.
    assert err(seeded, "tlaglagoon status LAG-01 approved --on 2026-03-01") == (
        "segregation_of_duties"
    )
    approved = ok(
        seeded, "tlaglagoon status LAG-01 approved --on 2026-03-01", actor="consent.lead"
    )["tlag_lagoon"]
    assert approved["approved_by"] == "consent.lead"
    # Layout locked: no new or voided turbines after approval.
    fields = _turbine_fields("TUR-02")
    assert err(seeded, TURBINE.format(**fields)) == "tlag_layout_locked"
    assert err(seeded, "tlagturbine status TUR-01 void") == "tlag_layout_locked"


def test_operating_needs_commissioned_turbine(seeded: Runner) -> None:
    fleet(seeded)
    ok(seeded, "tlaglagoon status LAG-01 approved --on 2026-03-01", actor="consent.lead")
    assert (
        err(
            seeded,
            "tlaglagoon status LAG-01 operating --on 2026-05-01",
            actor="consent.lead",
        )
        == "tlag_no_commissioned_turbine"
    )
    # Installation and commissioning are second-person, in order.
    assert err(seeded, "tlagturbine status TUR-01 installed --on 2026-03-10") == (
        "segregation_of_duties"
    )
    ok(seeded, "tlagturbine status TUR-01 installed --on 2026-03-10", actor="build.lead")
    assert (
        err(
            seeded,
            "tlagturbine status TUR-01 commissioned --on 2026-03-01",
            actor="build.lead",
        )
        == "tlag_event_out_of_order"
    )
    ok(seeded, "tlagturbine status TUR-01 commissioned --on 2026-04-10", actor="build.lead")
    operating = ok(
        seeded, "tlaglagoon status LAG-01 operating --on 2026-05-01", actor="consent.lead"
    )["tlag_lagoon"]
    assert operating["operating_by"] == "consent.lead"
    assert operating["commissioned_turbines"] == 1
