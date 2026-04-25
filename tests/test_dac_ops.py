"""DAC contactors and regeneration cycles.

The envelope gates: sorbent temperature ceilings, face-velocity
and nominal-capture caps, one live contactor reference per
train, second-person approval, mode/pressure/steam/temperature
agreement on regeneration, derived recovery and result, and
retirement blocked by unverified child records. Purity, ageing
and the contactor report live in ``test_dac_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok

CONTACTOR = (
    "daccontactor add {code} --site {site} --train-ref {train}"
    " --contactor-ref {ref} --sorbent-kind {kind}"
    " --regen-mode {mode} --commissioned-on {commissioned}"
    " --sorbent-mass-kg {mass} --frontal-area-milli-m2 {area}"
    " --air-flow-milli-m3-s {air} --nominal-co2-kg-day {nominal}"
    " --max-regen-temp-milli-c {temp} --min-purity-bp {purity}"
    " --design-cycles {cycles}"
)
REGEN = (
    "dacregen add {code} --contactor {contactor} --cycle-ref {cycle}"
    " --regenerated-on {regenerated} --mode {mode}"
    " --duration-minutes {duration} --peak-temp-milli-c {peak}"
    " --pressure-milli-bar {pressure} --steam-kg-milli {steam}"
    " --energy-kwh-milli {energy}"
    " --adsorbed-co2-kg-milli {adsorbed}"
    " --released-co2-kg-milli {released}"
)


def _contactor_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "train": "T1",
        "ref": f"C-{code}",
        "kind": "amine_silica",
        "mode": "tvsa",
        "commissioned": "2026-01-01",
        "mass": "10000",
        "area": "100000",
        "air": "200000",
        "nominal": "1000",
        "temp": "120000",
        "purity": "9500",
        "cycles": "10000",
    }
    fields.update(over)
    return fields


def add_contactor(run: Runner, code: str = "DAC-01", **over: str) -> dict:  # type: ignore[type-arg]
    text = CONTACTOR.format(**_contactor_fields(code, **over))
    return ok(run, text)["dac_contactor"]


def active_contactor(run: Runner, code: str = "DAC-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_contactor(run, code, **over)
    return ok(
        run,
        f"daccontactor status {code} active --on 2026-01-02",
        actor="qa.lead",
    )["dac_contactor"]


def _regen_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "contactor": "DAC-01",
        "cycle": f"CY-{code}",
        "regenerated": "2026-01-05",
        "mode": "tvsa",
        "duration": "120",
        "peak": "100000",
        "pressure": "200",
        "steam": "0",
        "energy": "1900000",
        "adsorbed": "1000000",
        "released": "950000",
    }
    fields.update(over)
    return fields


def add_regen(run: Runner, code: str = "RG-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, REGEN.format(**_regen_fields(code, **over)))["dac_regeneration"]


def verified_regen(run: Runner, code: str = "RG-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_regen(run, code, **over)
    return ok(
        run,
        f"dacregen status {code} verified --on {over.get('verified_on', '2026-01-06')}",
        actor="qa.lead",
    )["dac_regeneration"]


def test_contactor_envelope_and_derived_figures(seeded: Runner) -> None:
    contactor = add_contactor(seeded)
    assert contactor["status"] == "draft"
    assert contactor["site"] == "SITE-01"
    assert contactor["sorbent_kind"] == "amine_silica"
    assert contactor["frontal_area_m2"] == "100.000"
    assert contactor["air_flow_m3_s"] == "200.000"
    assert contactor["max_regen_temp_c"] == "120.000"
    assert contactor["min_purity_percent"] == "95.00%"
    assert contactor["face_velocity_milli_m_s"] == 2000
    assert contactor["nominal_bp"] == 1000
    assert contactor["regenerations"] == 0
    assert contactor["verified_co2_kg_milli"] == 0
    assert contactor["last_regenerated_on"] is None
    assert contactor["unverified_count"] == 0
    assert contactor["approved_by"] is None


def test_contactor_sorbent_temperature_ceilings(seeded: Runner) -> None:
    ceilings = {
        "amine_silica": 130000,
        "zeolite": 300000,
        "mof": 200000,
        "carbonate": 250000,
    }
    for index, (kind, ceiling) in enumerate(ceilings.items()):
        edge = add_contactor(seeded, f"DAC-E{index}", kind=kind, temp=str(ceiling))
        assert edge["max_regen_temp_milli_c"] == ceiling
        if ceiling < 300000:
            over = CONTACTOR.format(
                **_contactor_fields(f"DAC-X{index}", kind=kind, temp=str(ceiling + 1))
            )
            assert err(seeded, over) == "dac_temp_above_sorbent"


def test_contactor_face_velocity_and_nominal_caps(seeded: Runner) -> None:
    edge = add_contactor(seeded, "DAC-FAST", air="300000", nominal="20000")
    assert edge["face_velocity_milli_m_s"] == 3000
    assert edge["nominal_bp"] == 20000
    fast = CONTACTOR.format(**_contactor_fields("DAC-X1", air="300100"))
    assert err(seeded, fast) == "dac_face_velocity_high"
    promised = CONTACTOR.format(**_contactor_fields("DAC-X2", nominal="20001"))
    assert err(seeded, promised) == "dac_nominal_above_sorbent"
    small = add_contactor(seeded, "DAC-SMALL", mass="100", nominal="200")
    assert small["nominal_bp"] == 20000


def test_contactor_numeric_ranges(seeded: Runner) -> None:
    cases = [
        ({"mass": "9"}, "dac_sorbent_mass_kg_out_of_range"),
        ({"mass": "1000001"}, "dac_sorbent_mass_kg_out_of_range"),
        ({"area": "999"}, "dac_frontal_area_milli_m2_out_of_range"),
        ({"area": "10000001"}, "dac_frontal_area_milli_m2_out_of_range"),
        ({"air": "99"}, "dac_air_flow_milli_m3_s_out_of_range"),
        ({"air": "100000001"}, "dac_air_flow_milli_m3_s_out_of_range"),
        ({"nominal": "0"}, "dac_nominal_co2_kg_day_out_of_range"),
        ({"nominal": "10000001"}, "dac_nominal_co2_kg_day_out_of_range"),
        ({"temp": "19999"}, "dac_max_regen_temp_milli_c_out_of_range"),
        ({"temp": "300001"}, "dac_max_regen_temp_milli_c_out_of_range"),
        ({"purity": "8999"}, "dac_min_purity_bp_out_of_range"),
        ({"purity": "10000"}, "dac_min_purity_bp_out_of_range"),
        ({"cycles": "99"}, "dac_design_cycles_out_of_range"),
        ({"cycles": "1000001"}, "dac_design_cycles_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = CONTACTOR.format(**_contactor_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_contactor_duplicate_ref_and_code(seeded: Runner) -> None:
    add_contactor(seeded)
    duplicate = CONTACTOR.format(**_contactor_fields("DAC-02", ref="C-DAC-01"))
    assert err(seeded, duplicate) == "dac_contactor_duplicate_ref"
    other_train = add_contactor(seeded, "DAC-03", train="T2", ref="C-DAC-01")
    assert other_train["train_ref"] == "T2"
    dupe_code = CONTACTOR.format(**_contactor_fields("DAC-01", ref="C-OTHER"))
    assert err(seeded, dupe_code) == "duplicate_code"


def test_contactor_unknown_site_and_kind(seeded: Runner) -> None:
    unknown = CONTACTOR.format(**_contactor_fields("DAC-09", site="SITE-99"))
    assert err(seeded, unknown) in ("not_found", "site_not_found")
    bad_kind = CONTACTOR.format(**_contactor_fields("DAC-10", kind="amine_liquid"))
    with pytest.raises(SystemExit):
        seeded(*bad_kind.split())
    bad_mode = CONTACTOR.format(**_contactor_fields("DAC-11", mode="microwave"))
    with pytest.raises(SystemExit):
        seeded(*bad_mode.split())


def test_contactor_approval_is_second_person(seeded: Runner) -> None:
    add_contactor(seeded)
    same = "daccontactor status DAC-01 active --on 2026-01-02"
    assert err(seeded, same) == "segregation_of_duties"
    early = "daccontactor status DAC-01 active --on 2025-12-31"
    assert err(seeded, early, actor="qa.lead") == ("dac_contactor_activated_before_commissioned")
    active = ok(seeded, same, actor="qa.lead")["dac_contactor"]
    assert active["status"] == "active"
    assert active["approved_by"] == "qa.lead"
    assert active["approved_on"] == "2026-01-02"
    suspended = ok(seeded, "daccontactor status DAC-01 suspended --on 2026-01-03")
    assert suspended["dac_contactor"]["status"] == "suspended"
    resumed = ok(seeded, "daccontactor status DAC-01 active --on 2026-01-04")
    assert resumed["dac_contactor"]["approved_by"] == "qa.lead"
    bad = "daccontactor status DAC-01 draft --on 2026-01-05"
    assert err(seeded, bad) == "bad_transition"


def test_contactor_retirement_gates(seeded: Runner) -> None:
    active_contactor(seeded)
    add_regen(seeded)
    blocked = "daccontactor status DAC-01 retired --on 2026-02-01"
    assert err(seeded, blocked, actor="qa.lead") == ("dac_contactor_regenerations_unverified")
    ok(seeded, "dacregen status RG-01 verified --on 2026-01-06", actor="qa.lead")
    assert err(seeded, blocked) == "segregation_of_duties"
    early = "daccontactor status DAC-01 retired --on 2025-12-31"
    assert err(seeded, early, actor="qa.lead") == ("dac_contactor_retired_before_commissioned")
    retired = ok(seeded, blocked, actor="qa.lead")["dac_contactor"]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "qa.lead"
    replacement = add_contactor(seeded, "DAC-02", ref="C-DAC-01")
    assert replacement["contactor_ref"] == "C-DAC-01"
    again = "daccontactor status DAC-01 active --on 2026-02-02"
    assert err(seeded, again, actor="qa.lead") == "bad_transition"


def test_contactor_list_filters_and_show(seeded: Runner) -> None:
    active_contactor(seeded)
    add_contactor(seeded, "DAC-02", kind="zeolite", temp="250000", train="T2")
    add_contactor(seeded, "DAC-03", kind="zeolite", temp="250000")
    listed = ok(seeded, "daccontactor list")["dac_contactors"]
    assert [row["code"] for row in listed] == ["DAC-01", "DAC-03", "DAC-02"]
    zeolite = ok(seeded, "daccontactor list --sorbent-kind zeolite")
    assert [row["code"] for row in zeolite["dac_contactors"]] == ["DAC-03", "DAC-02"]
    active = ok(seeded, "daccontactor list --status active")["dac_contactors"]
    assert [row["code"] for row in active] == ["DAC-01"]
    train = ok(seeded, "daccontactor list --train-ref T2")["dac_contactors"]
    assert [row["code"] for row in train] == ["DAC-02"]
    site = ok(seeded, "daccontactor list --site SITE-01")["dac_contactors"]
    assert len(site) == 3
    shown = ok(seeded, "daccontactor show DAC-02")["dac_contactor"]
    assert shown["sorbent_kind"] == "zeolite"
    assert err(seeded, "daccontactor show DAC-99") == "dac_contactor_not_found"
    status, _, text = seeded("daccontactor", "list", as_json=False)
    assert status == 0
    assert "DAC-01" in text


def test_regen_derived_pass_and_figures(seeded: Runner) -> None:
    active_contactor(seeded)
    cycle = add_regen(seeded)
    assert cycle["status"] == "recorded"
    assert cycle["result"] == "pass"
    assert cycle["passed"] is True
    assert cycle["recovery_bp"] == 9500
    assert cycle["recovery_percent"] == "95.00%"
    assert cycle["specific_energy_milli_kwh_kg"] == 2000
    assert cycle["working_milli_kg_per_kg"] == 100
    assert cycle["retained_co2_kg_milli"] == 50000
    assert cycle["peak_temp_c"] == "100.000"
    contactor = ok(seeded, "daccontactor show DAC-01")["dac_contactor"]
    assert contactor["regenerations"] == 1
    assert contactor["unverified_regenerations"] == 1
    assert contactor["verified_co2_kg_milli"] == 0
    assert contactor["last_regenerated_on"] == "2026-01-05"
    verified = ok(seeded, "dacregen status RG-01 verified --on 2026-01-06", actor="qa.lead")[
        "dac_regeneration"
    ]
    assert verified["verified_by"] == "qa.lead"
    contactor = ok(seeded, "daccontactor show DAC-01")["dac_contactor"]
    assert contactor["verified_regenerations"] == 1
    assert contactor["verified_co2_kg_milli"] == 950000


def test_regen_result_boundaries(seeded: Runner) -> None:
    active_contactor(seeded)
    # Exactly 90% recovery and exactly the TVSA energy ceiling pass.
    edge = add_regen(seeded, "RG-EDGE", released="900000", energy="2250000")
    assert edge["recovery_bp"] == 9000
    assert edge["specific_energy_milli_kwh_kg"] == 2500
    assert edge["result"] == "pass"
    low_recovery = add_regen(seeded, "RG-LOW", released="899000")
    assert low_recovery["result"] == "fail"
    hungry = add_regen(seeded, "RG-HUNGRY", energy="2376000")
    assert hungry["specific_energy_milli_kwh_kg"] == 2501
    assert hungry["result"] == "fail"
    nothing = add_regen(seeded, "RG-NONE", released="0", energy="0")
    assert nothing["recovery_bp"] == 0
    assert nothing["specific_energy_milli_kwh_kg"] is None
    assert nothing["result"] == "fail"
    contactor = ok(seeded, "daccontactor show DAC-01")["dac_contactor"]
    assert contactor["failed_regenerations"] == 3


def test_regen_mode_envelopes(seeded: Runner) -> None:
    active_contactor(seeded, "DAC-VSA", mode="vsa", temp="60000")
    vsa = add_regen(
        seeded,
        "RG-VSA",
        contactor="DAC-VSA",
        mode="vsa",
        peak="40000",
        pressure="100",
        energy="1425000",
    )
    assert vsa["result"] == "pass"
    active_contactor(seeded, "DAC-TSA", kind="zeolite", mode="tsa", temp="250000")
    tsa = add_regen(
        seeded,
        "RG-TSA",
        contactor="DAC-TSA",
        mode="tsa",
        peak="200000",
        pressure="1100",
        energy="2850000",
    )
    assert tsa["result"] == "pass"
    active_contactor(seeded, "DAC-STM", mode="steam")
    steam = add_regen(
        seeded,
        "RG-STM",
        contactor="DAC-STM",
        mode="steam",
        peak="110000",
        pressure="1200",
        steam="500000",
        energy="3325000",
    )
    assert steam["result"] == "pass"
    assert steam["steam_kg_milli"] == 500000


def test_regen_gates(seeded: Runner) -> None:
    active_contactor(seeded)
    cases = [
        ({"mode": "tsa", "pressure": "1100"}, "dac_mode_contactor_mismatch"),
        ({"steam": "1000"}, "dac_steam_mode_mismatch"),
        ({"mode": "steam", "pressure": "1200"}, "dac_steam_mode_mismatch"),
        ({"pressure": "1000"}, "dac_pressure_mode_mismatch"),
        ({"peak": "59000"}, "dac_temp_mode_mismatch"),
        ({"peak": "141000"}, "dac_temp_mode_mismatch"),
        ({"peak": "121000"}, "dac_temp_above_contactor"),
        ({"released": "1000001"}, "dac_released_above_adsorbed"),
        ({"adsorbed": "3001000", "released": "3001000"}, "dac_adsorbed_above_working_capacity"),
        ({"regenerated": "2025-12-31"}, "dac_regeneration_before_contactor"),
        ({"contactor": "DAC-99"}, "dac_contactor_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        text = REGEN.format(**_regen_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code, over
    add_regen(seeded)
    duplicate = REGEN.format(**_regen_fields("RG-02", cycle="CY-RG-01"))
    assert err(seeded, duplicate) == "dac_regeneration_duplicate_cycle"
    dupe_code = REGEN.format(**_regen_fields("RG-01", cycle="CY-OTHER"))
    assert err(seeded, dupe_code) == "duplicate_code"


def test_regen_working_capacity_edge(seeded: Runner) -> None:
    active_contactor(seeded)
    edge = add_regen(seeded, adsorbed="3000000", released="2850000", energy="5700000")
    assert edge["working_milli_kg_per_kg"] == 300
    assert edge["result"] == "pass"


def test_regen_needs_active_contactor(seeded: Runner) -> None:
    add_contactor(seeded)
    draft = REGEN.format(**_regen_fields("RG-DRAFT"))
    assert err(seeded, draft) == "dac_contactor_not_active"
    ok(seeded, "daccontactor status DAC-01 active --on 2026-01-02", actor="qa.lead")
    ok(seeded, "daccontactor status DAC-01 suspended --on 2026-01-03")
    assert err(seeded, draft) == "dac_contactor_not_active"
    ok(seeded, "daccontactor status DAC-01 retired --on 2026-01-04", actor="qa.lead")
    assert err(seeded, draft) == "dac_contactor_retired"


def test_regen_numeric_ranges(seeded: Runner) -> None:
    active_contactor(seeded)
    cases = [
        ({"duration": "0"}, "dac_duration_minutes_out_of_range"),
        ({"duration": "1441"}, "dac_duration_minutes_out_of_range"),
        ({"peak": "-1"}, "dac_peak_temp_milli_c_out_of_range"),
        ({"peak": "300001"}, "dac_peak_temp_milli_c_out_of_range"),
        ({"pressure": "9"}, "dac_pressure_milli_bar_out_of_range"),
        ({"pressure": "2001"}, "dac_pressure_milli_bar_out_of_range"),
        ({"steam": "-1"}, "dac_steam_kg_milli_out_of_range"),
        ({"energy": "-1"}, "dac_energy_kwh_milli_out_of_range"),
        ({"adsorbed": "0"}, "dac_adsorbed_co2_kg_milli_out_of_range"),
        ({"released": "-1"}, "dac_released_co2_kg_milli_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = REGEN.format(**_regen_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_regen_verification_and_void(seeded: Runner) -> None:
    active_contactor(seeded)
    add_regen(seeded)
    same = "dacregen status RG-01 verified --on 2026-01-06"
    assert err(seeded, same) == "segregation_of_duties"
    early = "dacregen status RG-01 verified --on 2026-01-04"
    assert err(seeded, early, actor="qa.lead") == ("dac_regeneration_verified_before_regenerated")
    ok(seeded, same, actor="qa.lead")
    assert err(seeded, "dacregen status RG-01 void --on 2026-01-07") == ("bad_transition")
    add_regen(seeded, "RG-02")
    voided = ok(seeded, "dacregen status RG-02 void --on 2026-01-07")
    assert voided["dac_regeneration"]["status"] == "void"
    # A voided cycle reference may be recorded again.
    again = add_regen(seeded, "RG-03", cycle="CY-RG-02")
    assert again["cycle_ref"] == "CY-RG-02"
    assert err(seeded, "dacregen show RG-99") == "dac_regeneration_not_found"


def test_regen_list_filters(seeded: Runner) -> None:
    active_contactor(seeded)
    verified_regen(seeded)
    add_regen(seeded, "RG-02", regenerated="2026-01-06", released="800000")
    listed = ok(seeded, "dacregen list")["dac_regenerations"]
    assert [row["code"] for row in listed] == ["RG-01", "RG-02"]
    failed = ok(seeded, "dacregen list --result fail")["dac_regenerations"]
    assert [row["code"] for row in failed] == ["RG-02"]
    verified = ok(seeded, "dacregen list --status verified")["dac_regenerations"]
    assert [row["code"] for row in verified] == ["RG-01"]
    by_contactor = ok(seeded, "dacregen list --contactor DAC-01")
    assert len(by_contactor["dac_regenerations"]) == 2
    by_mode = ok(seeded, "dacregen list --mode tvsa")["dac_regenerations"]
    assert len(by_mode) == 2
    status, _, text = seeded("dacregen", "list", as_json=False)
    assert status == 0
    assert "RG-01" in text
