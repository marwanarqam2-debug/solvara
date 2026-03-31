"""Gigafactory formation channels and ageing racks.

The envelope gates: chemistry voltage ceilings, the 3C formation
cap, one live channel reference per line, second-person approval,
rack setpoint/kind agreement, one live rack reference per site
and retirement blocked by unverified child records. Grading,
safety checks and the channel report live in
``test_giga_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, ok

CHANNEL = (
    "gigachan add {code} --site {site} --line-ref {line}"
    " --channel-ref {channel} --chemistry {chemistry}"
    " --commissioned-on {commissioned} --slot-count {slots}"
    " --nominal-capacity-milli-ah {nominal}"
    " --max-current-milli-a {current}"
    " --max-voltage-milli-v {voltage}"
    " --min-temp-milli-c {min_temp} --max-temp-milli-c {max_temp}"
)
RACK = (
    "gigarack add {code} --site {site} --rack-ref {rack}"
    " --kind {kind} --commissioned-on {commissioned}"
    " --capacity-cells {capacity}"
    " --setpoint-temp-milli-c {setpoint}"
    " --tolerance-milli-c {tolerance}"
    " --min-ageing-hours {ageing}"
)


def _channel_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "line": "L1",
        "channel": f"C-{code}",
        "chemistry": "lfp",
        "commissioned": "2026-01-01",
        "slots": "512",
        "nominal": "100000",
        "current": "50000",
        "voltage": "3650",
        "min_temp": "18000",
        "max_temp": "30000",
    }
    fields.update(over)
    return fields


def add_channel(run: Runner, code: str = "CH-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHANNEL.format(**_channel_fields(code, **over)))["giga_channel"]


def active_channel(run: Runner, code: str = "CH-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_channel(run, code, **over)
    return ok(
        run,
        f"gigachan status {code} active --on 2026-01-02",
        actor="qa.lead",
    )["giga_channel"]


def _rack_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "rack": f"R-{code}",
        "kind": "high_temp",
        "commissioned": "2026-01-01",
        "capacity": "1024",
        "setpoint": "45000",
        "tolerance": "2000",
        "ageing": "72",
    }
    fields.update(over)
    return fields


def add_rack(run: Runner, code: str = "RK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, RACK.format(**_rack_fields(code, **over)))["giga_rack"]


def active_rack(run: Runner, code: str = "RK-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_rack(run, code, **over)
    return ok(
        run,
        f"gigarack status {code} active --on 2026-01-02",
        actor="qa.lead",
    )["giga_rack"]


def test_channel_envelope_and_derived_figures(seeded: Runner) -> None:
    channel = add_channel(seeded)
    assert channel["status"] == "draft"
    assert channel["site"] == "SITE-01"
    assert channel["chemistry"] == "lfp"
    assert channel["nominal_capacity_ah"] == "100.000"
    assert channel["max_current_a"] == "50.000"
    assert channel["max_voltage_v"] == "3.650"
    assert channel["c_rate_bp"] == 5000
    assert channel["temp_window_milli_c"] == 12000
    assert channel["batches"] == 0
    assert channel["verified_cells"] == 0
    assert channel["prime_yield_bp"] is None
    assert channel["reject_bp"] is None
    assert channel["safety_checks"] == 0
    assert channel["last_checked_on"] is None
    assert channel["approved_by"] is None


def test_channel_chemistry_voltage_ceilings(seeded: Runner) -> None:
    ceilings = {"lfp": 4000, "nmc": 4500, "nca": 4500, "lto": 3200}
    for index, (chemistry, ceiling) in enumerate(ceilings.items()):
        edge = add_channel(
            seeded,
            f"CH-E{index}",
            chemistry=chemistry,
            voltage=str(ceiling),
        )
        assert edge["max_voltage_milli_v"] == ceiling
        over = CHANNEL.format(
            **_channel_fields(
                f"CH-X{index}",
                chemistry=chemistry,
                voltage=str(ceiling + 1),
            )
        )
        assert err(seeded, over) == "giga_voltage_above_chemistry"


def test_channel_c_rate_cap(seeded: Runner) -> None:
    edge = add_channel(seeded, "CH-3C", current="300000")
    assert edge["c_rate_bp"] == 30000
    over = CHANNEL.format(**_channel_fields("CH-OVER", current="300100"))
    assert err(seeded, over) == "giga_current_above_c_rate"
    small = add_channel(seeded, "CH-SMALL", nominal="1000", current="3000")
    assert small["c_rate_bp"] == 30000


def test_channel_temp_window_gates(seeded: Runner) -> None:
    cases = [
        {"min_temp": "30000"},
        {"min_temp": "31000"},
        {"max_temp": "18000"},
        {"max_temp": "17000"},
    ]
    for index, over in enumerate(cases):
        text = CHANNEL.format(**_channel_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == "giga_temp_window_inverted"
    narrow = add_channel(seeded, "CH-NARROW", min_temp="29999")
    assert narrow["temp_window_milli_c"] == 1


def test_channel_numeric_ranges(seeded: Runner) -> None:
    cases = [
        ({"slots": "0"}, "giga_slot_count_out_of_range"),
        ({"slots": "100001"}, "giga_slot_count_out_of_range"),
        ({"nominal": "99"}, "giga_nominal_capacity_milli_ah_out_of_range"),
        ({"nominal": "1000001"}, "giga_nominal_capacity_milli_ah_out_of_range"),
        ({"current": "9"}, "giga_max_current_milli_a_out_of_range"),
        ({"current": "2000001"}, "giga_max_current_milli_a_out_of_range"),
        ({"voltage": "999"}, "giga_max_voltage_milli_v_out_of_range"),
        ({"voltage": "10001"}, "giga_max_voltage_milli_v_out_of_range"),
        ({"min_temp": "-20001"}, "giga_min_temp_milli_c_out_of_range"),
        ({"min_temp": "40001"}, "giga_min_temp_milli_c_out_of_range"),
        ({"max_temp": "-1"}, "giga_max_temp_milli_c_out_of_range"),
        ({"max_temp": "80001"}, "giga_max_temp_milli_c_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = CHANNEL.format(**_channel_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_channel_duplicate_ref_and_code(seeded: Runner) -> None:
    add_channel(seeded)
    duplicate_ref = CHANNEL.format(**_channel_fields("CH-02", channel="C-CH-01"))
    assert err(seeded, duplicate_ref) == "giga_channel_duplicate_ref"
    other_line = add_channel(seeded, "CH-03", line="L2", channel="C-CH-01")
    assert other_line["line_ref"] == "L2"
    dupe_code = CHANNEL.format(**_channel_fields("CH-01", channel="C-OTHER"))
    assert err(seeded, dupe_code) == "duplicate_code"


def test_channel_unknown_site_and_chemistry(seeded: Runner) -> None:
    unknown_site = CHANNEL.format(**_channel_fields("CH-09", site="SITE-99"))
    assert err(seeded, unknown_site) in ("not_found", "site_not_found")
    bad_chemistry = CHANNEL.format(**_channel_fields("CH-10", chemistry="lead_acid"))
    with pytest.raises(SystemExit):
        seeded(*bad_chemistry.split())


def test_channel_approval_is_second_person(seeded: Runner) -> None:
    add_channel(seeded)
    same = "gigachan status CH-01 active --on 2026-01-02"
    assert err(seeded, same) == "segregation_of_duties"
    early = "gigachan status CH-01 active --on 2025-12-31"
    assert err(seeded, early, actor="qa.lead") == "giga_channel_activated_before_commissioned"
    active = ok(seeded, same, actor="qa.lead")["giga_channel"]
    assert active["status"] == "active"
    assert active["approved_by"] == "qa.lead"
    assert active["approved_on"] == "2026-01-02"
    suspended = ok(seeded, "gigachan status CH-01 suspended --on 2026-01-03")
    assert suspended["giga_channel"]["status"] == "suspended"
    resumed = ok(seeded, "gigachan status CH-01 active --on 2026-01-04")
    assert resumed["giga_channel"]["approved_by"] == "qa.lead"
    bad = "gigachan status CH-01 draft --on 2026-01-05"
    assert err(seeded, bad) == "bad_transition"


def test_channel_retirement_gates(seeded: Runner) -> None:
    active_channel(seeded)
    same = "gigachan status CH-01 retired --on 2026-02-01"
    assert err(seeded, same) == "segregation_of_duties"
    early = "gigachan status CH-01 retired --on 2025-12-31"
    assert err(seeded, early, actor="qa.lead") == "giga_channel_retired_before_commissioned"
    retired = ok(seeded, same, actor="qa.lead")["giga_channel"]
    assert retired["status"] == "retired"
    assert retired["retired_by"] == "qa.lead"
    # The live reference is free again after retirement.
    replacement = add_channel(seeded, "CH-02", channel="C-CH-01")
    assert replacement["channel_ref"] == "C-CH-01"
    again = "gigachan status CH-01 active --on 2026-02-02"
    assert err(seeded, again, actor="qa.lead") == "bad_transition"


def test_channel_list_filters_and_show(seeded: Runner) -> None:
    active_channel(seeded)
    add_channel(seeded, "CH-02", chemistry="nmc", voltage="4200", line="L2")
    add_channel(seeded, "CH-03", chemistry="nmc", voltage="4200")
    listed = ok(seeded, "gigachan list")["giga_channels"]
    assert [row["code"] for row in listed] == ["CH-01", "CH-03", "CH-02"]
    nmc = ok(seeded, "gigachan list --chemistry nmc")["giga_channels"]
    assert [row["code"] for row in nmc] == ["CH-03", "CH-02"]
    active = ok(seeded, "gigachan list --status active")["giga_channels"]
    assert [row["code"] for row in active] == ["CH-01"]
    line = ok(seeded, "gigachan list --line-ref L2")["giga_channels"]
    assert [row["code"] for row in line] == ["CH-02"]
    site = ok(seeded, "gigachan list --site SITE-01")["giga_channels"]
    assert len(site) == 3
    shown = ok(seeded, "gigachan show CH-02")["giga_channel"]
    assert shown["chemistry"] == "nmc"
    assert err(seeded, "gigachan show CH-99") == "giga_channel_not_found"
    status, _, text = seeded("gigachan", "list", as_json=False)
    assert status == 0
    assert "CH-01" in text


def test_rack_kind_setpoint_agreement(seeded: Runner) -> None:
    rack = add_rack(seeded)
    assert rack["kind"] == "high_temp"
    assert rack["setpoint_temp_c"] == "45.000"
    assert rack["band_low_milli_c"] == 43000
    assert rack["band_high_milli_c"] == 47000
    assert rack["batches"] == 0
    assert rack["largest_batch_bp"] == 0
    ambient = add_rack(seeded, "RK-AMB", kind="ambient", setpoint="25000")
    assert ambient["kind"] == "ambient"
    low = add_rack(seeded, "RK-LOW", kind="low_temp", setpoint="5000")
    assert low["kind"] == "low_temp"
    cases = [
        {"kind": "high_temp", "setpoint": "35000"},
        {"kind": "high_temp", "setpoint": "25000"},
        {"kind": "ambient", "setpoint": "14999"},
        {"kind": "ambient", "setpoint": "35001"},
        {"kind": "low_temp", "setpoint": "15000"},
        {"kind": "low_temp", "setpoint": "45000"},
    ]
    for index, over in enumerate(cases):
        text = RACK.format(**_rack_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == "giga_rack_setpoint_kind_mismatch"
    for index, (kind, setpoint) in enumerate(
        [
            ("low_temp", "14999"),
            ("ambient", "15000"),
            ("ambient", "35000"),
            ("high_temp", "35001"),
        ]
    ):
        edge = add_rack(seeded, f"RK-E{index}", kind=kind, setpoint=setpoint)
        assert edge["kind"] == kind


def test_rack_numeric_ranges(seeded: Runner) -> None:
    cases = [
        ({"capacity": "0"}, "giga_capacity_cells_out_of_range"),
        ({"capacity": "1000001"}, "giga_capacity_cells_out_of_range"),
        ({"setpoint": "-10001"}, "giga_setpoint_temp_milli_c_out_of_range"),
        ({"setpoint": "70001"}, "giga_setpoint_temp_milli_c_out_of_range"),
        ({"tolerance": "99"}, "giga_tolerance_milli_c_out_of_range"),
        ({"tolerance": "10001"}, "giga_tolerance_milli_c_out_of_range"),
        ({"ageing": "0"}, "giga_min_ageing_hours_out_of_range"),
        ({"ageing": "721"}, "giga_min_ageing_hours_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        text = RACK.format(**_rack_fields(f"BAD-{index}", **over))
        assert err(seeded, text) == code


def test_rack_duplicate_ref_and_lifecycle(seeded: Runner) -> None:
    add_rack(seeded)
    duplicate = RACK.format(**_rack_fields("RK-02", rack="R-RK-01"))
    assert err(seeded, duplicate) == "giga_rack_duplicate_ref"
    same = "gigarack status RK-01 active --on 2026-01-02"
    assert err(seeded, same) == "segregation_of_duties"
    early = "gigarack status RK-01 active --on 2025-12-31"
    assert err(seeded, early, actor="qa.lead") == "giga_rack_activated_before_commissioned"
    active = ok(seeded, same, actor="qa.lead")["giga_rack"]
    assert active["approved_by"] == "qa.lead"
    suspended = ok(seeded, "gigarack status RK-01 suspended --on 2026-01-03")
    assert suspended["giga_rack"]["status"] == "suspended"
    resumed = ok(seeded, "gigarack status RK-01 active --on 2026-01-04")
    assert resumed["giga_rack"]["status"] == "active"
    retire_same = "gigarack status RK-01 retired --on 2026-02-01"
    assert err(seeded, retire_same) == "segregation_of_duties"
    retired = ok(seeded, retire_same, actor="qa.lead")["giga_rack"]
    assert retired["retired_on"] == "2026-02-01"
    replacement = add_rack(seeded, "RK-03", rack="R-RK-01")
    assert replacement["rack_ref"] == "R-RK-01"
    assert err(seeded, "gigarack show RK-99") == "giga_rack_not_found"


def test_rack_list_filters(seeded: Runner) -> None:
    active_rack(seeded)
    add_rack(seeded, "RK-02", kind="ambient", setpoint="25000")
    add_rack(seeded, "RK-03", kind="low_temp", setpoint="5000")
    listed = ok(seeded, "gigarack list")["giga_racks"]
    assert [row["code"] for row in listed] == ["RK-01", "RK-02", "RK-03"]
    ambient = ok(seeded, "gigarack list --kind ambient")["giga_racks"]
    assert [row["code"] for row in ambient] == ["RK-02"]
    active = ok(seeded, "gigarack list --status active")["giga_racks"]
    assert [row["code"] for row in active] == ["RK-01"]
    status, _, text = seeded("gigarack", "list", as_json=False)
    assert status == 0
    assert "RK-01" in text
