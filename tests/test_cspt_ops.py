"""CSP tower, heliostat calibration, stress check and flux map gates."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok

TOWER = (
    "csptower add {code} --plant {plant} --field {field}"
    " --receiver {receiver} --commissioned-on {commissioned}"
    " --height-m {height} --receiver-elevation-m {elevation}"
    " --aim-point-count {aim} --design-flux-kw-m2 {design}"
    " --max-flux-kw-m2 {limit}"
)
CALIB = (
    "csptcalib add {code} --tower {tower} --heliostat-ref {ref}"
    " --method {method} --calibrated-on {on}"
    " --azimuth-error-mdeg {azimuth} --elevation-error-mdeg {elevation}"
    " --correction-bp {correction} --result {result}"
)
STRESS = (
    "csptstress add {code} --tower {tower} --panel-ref {panel}"
    " --method {method} --checked-on {on}"
    " --peak-temp-tenths-c {peak} --delta-temp-tenths-c {delta}"
    " --strain-micro {strain} --allowable-strain-micro {allowable}"
    " --cycle-count {cycles} --result {result}"
)
FLUX = (
    "csptflux add {code} --tower {tower} --mapped-on {on}"
    " --dni-w-m2 {dni} --peak-flux-kw-m2 {peak}"
    " --mean-flux-kw-m2 {mean} --uniformity-bp {uniformity}"
    " --spillage-bp {spillage} --aim-points-used {aim}"
    " --result {result}"
)


def seed_tower_plant(run: Runner, technology: str = "tower") -> None:
    ok(
        run,
        "cspplant add CSP-01 --site SITE-01 --name Tower1"
        f" --technology {technology} --rated-kw 50000"
        " --thermal-capacity-kw 150000 --aperture-m2 500000"
        " --design-dni-w-m2 900 --cold-temp-c 290 --hot-temp-c 565"
        " --min-load-percent 10",
    )
    ok(
        run,
        "heliofield add HF-01 --plant CSP-01 --mirror-count 2"
        " --mirror-area-m2 40 --reflectivity-target-percent 94"
        " --wash-interval-days 30",
    )
    ok(
        run,
        "cspreceiver add REC-01 --plant CSP-01 --kind external"
        " --rated-thermal-kw 150000 --max-temp-c 600"
        " --efficiency-percent 90",
    )


def _tower_fields(code: str = "TWR-01", **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "plant": "CSP-01",
        "field": "HF-01",
        "receiver": "REC-01",
        "commissioned": "2026-01-01",
        "height": "140",
        "elevation": "120",
        "aim": "24",
        "design": "800",
        "limit": "1000",
    }
    fields.update(over)
    return fields


def add_tower(run: Runner, code: str = "TWR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TOWER.format(**_tower_fields(code, **over)))["cspt_tower"]


def add_calib(run: Runner, code: str = "CAL-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "tower": "TWR-01",
        "ref": "H-001",
        "method": "beam_target",
        "on": "2026-01-02",
        "azimuth": "120",
        "elevation": "-80",
        "correction": "9500",
        "result": "pass",
    }
    fields.update(over)
    return ok(run, CALIB.format(**fields))["cspt_calibration"]


def add_stress(run: Runner, code: str = "STR-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "tower": "TWR-01",
        "panel": "P-01",
        "method": "strain_gauge",
        "on": "2026-01-02",
        "peak": "5800",
        "delta": "900",
        "strain": "1200",
        "allowable": "2000",
        "cycles": "40",
        "result": "pass",
    }
    fields.update(over)
    return ok(run, STRESS.format(**fields))["cspt_stress_check"]


def add_flux(run: Runner, code: str = "FLX-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "tower": "TWR-01",
        "on": "2026-01-02",
        "dni": "900",
        "peak": "850",
        "mean": "600",
        "uniformity": "8200",
        "spillage": "600",
        "aim": "24",
        "result": "pass",
    }
    fields.update(over)
    return ok(run, FLUX.format(**fields))["cspt_flux_map"]


def verified(run: Runner, group: str, code: str) -> dict:  # type: ignore[type-arg]
    return ok(run, f"{group} status {code} verified --on 2026-01-03", actor="chief.engineer")


def active_tower(run: Runner) -> dict:  # type: ignore[type-arg]
    seed_tower_plant(run)
    add_tower(run)
    add_calib(run)
    verified(run, "csptcalib", "CAL-01")
    add_stress(run)
    verified(run, "csptstress", "STR-01")
    add_flux(run)
    verified(run, "csptflux", "FLX-01")
    return ok(run, "csptower status TWR-01 active --on 2026-01-04", actor="chief.engineer")[
        "cspt_tower"
    ]


def test_tower_envelope_and_activation_gates(seeded: Runner) -> None:
    seed_tower_plant(seeded)
    tower = add_tower(seeded)
    assert tower["status"] == "draft"
    assert tower["plant"] == "CSP-01" and tower["receiver"] == "REC-01"
    assert tower["flux_headroom_kw_m2"] == 200
    assert tower["mirror_count"] == 2 and tower["calibrated_bp"] == 0
    # A receiver sits on one live tower only.
    assert err(seeded, TOWER.format(**_tower_fields("TWR-02"))) == ("cspt_receiver_already_towered")
    # No flux map yet: activation refused even second-person.
    status, code = err_status(
        seeded, "csptower status TWR-01 active --on 2026-01-04", actor="chief.engineer"
    )
    assert status == 1 and code == "cspt_flux_not_covering"
    add_flux(seeded)
    verified(seeded, "csptflux", "FLX-01")
    assert (
        err(seeded, "csptower status TWR-01 active --on 2026-01-04", actor="chief.engineer")
        == "cspt_stress_not_covering"
    )
    add_stress(seeded)
    verified(seeded, "csptstress", "STR-01")
    # Approval is second-person.
    assert err(seeded, "csptower status TWR-01 active --on 2026-01-04") != ""
    active = ok(seeded, "csptower status TWR-01 active --on 2026-01-04", actor="chief.engineer")[
        "cspt_tower"
    ]
    assert active["status"] == "active" and active["approved_by"] == "chief.engineer"
    assert active["flux_expires_on"] == "2026-07-01"
    assert active["stress_next_due_on"] == "2027-01-02"
    listed = ok(seeded, "csptower list --plant CSP-01 --status active")
    assert listed["count"] == 1
    shown = ok(seeded, "csptower show TWR-01")["cspt_tower"]
    assert shown["code"] == "TWR-01"


def test_tower_validation_and_plant_kind(seeded: Runner) -> None:
    seed_tower_plant(seeded, technology="trough")
    assert err(seeded, TOWER.format(**_tower_fields())) == "cspt_plant_not_tower"


def test_tower_geometry_validation(seeded: Runner) -> None:
    seed_tower_plant(seeded)
    assert err(seeded, TOWER.format(**_tower_fields(elevation="200"))) == (
        "cspt_receiver_above_tower"
    )
    assert err(seeded, TOWER.format(**_tower_fields(limit="700"))) == (
        "cspt_flux_limit_below_design"
    )
    assert err(seeded, TOWER.format(**_tower_fields(height="10"))) == ("cspt_height_m_out_of_range")


def test_heliostat_calibration_result_bands(seeded: Runner) -> None:
    seed_tower_plant(seeded)
    add_tower(seeded)
    calib = add_calib(seeded)
    assert calib["expires_on"] == "2026-07-01"  # 180-day tower interval
    assert calib["max_abs_error_mdeg"] == 120
    assert calib["covers_tower"] is False
    assert (
        err(
            seeded,
            CALIB.format(
                **{
                    "code": "CAL-02",
                    "tower": "TWR-01",
                    "ref": "H-001",
                    "method": "camera",
                    "on": "2026-01-02",
                    "azimuth": "10",
                    "elevation": "10",
                    "correction": "9900",
                    "result": "pass",
                }
            ),
        )
        == "cspt_calibration_duplicate_day"
    )
    bad = {
        "code": "CAL-03",
        "tower": "TWR-01",
        "ref": "H-002",
        "method": "camera",
        "on": "2026-01-02",
        "azimuth": "900",
        "elevation": "10",
        "correction": "9900",
        "result": "pass",
    }
    assert err(seeded, CALIB.format(**bad)) == "cspt_calibration_pass_inconsistent"
    bad["result"] = "conditional"
    assert err(seeded, CALIB.format(**bad)) == "cspt_calibration_conditional_inconsistent"
    bad["result"] = "fail"
    assert ok(seeded, CALIB.format(**bad))["cspt_calibration"]["result"] == "fail"
    # Verification is second-person and stamps cover.
    assert err(seeded, "csptcalib status CAL-01 verified --on 2026-01-03") != ""
    done = verified(seeded, "csptcalib", "CAL-01")["cspt_calibration"]
    assert done["covers_tower"] is True and done["verified_by"] == "chief.engineer"
    tower = ok(seeded, "csptower show TWR-01")["cspt_tower"]
    assert tower["calibrated_heliostats"] == 1 and tower["calibrated_bp"] == 5000
    listed = ok(seeded, "csptcalib list --tower TWR-01 --result pass")
    assert listed["count"] == 1


def test_stress_and_flux_result_bands(seeded: Runner) -> None:
    seed_tower_plant(seeded)
    add_tower(seeded)
    stress = add_stress(seeded)
    assert stress["strain_bp"] == 6000 and stress["peak_temp_c"] == "580.0"
    over = {
        "code": "STR-02",
        "tower": "TWR-01",
        "panel": "P-02",
        "method": "visual",
        "on": "2026-01-02",
        "peak": "5800",
        "delta": "900",
        "strain": "1900",
        "allowable": "2000",
        "cycles": "1",
        "result": "pass",
    }
    assert err(seeded, STRESS.format(**over)) == "cspt_stress_pass_inconsistent"
    over["result"] = "conditional"
    assert ok(seeded, STRESS.format(**over))["cspt_stress_check"]["result"] == "conditional"
    flux = add_flux(seeded)
    assert flux["flux_headroom_kw_m2"] == 150
    assert flux["expires_on"] == "2026-07-01"
    hot = {
        "code": "FLX-02",
        "tower": "TWR-01",
        "on": "2026-01-03",
        "dni": "900",
        "peak": "1100",
        "mean": "600",
        "uniformity": "8200",
        "spillage": "600",
        "aim": "24",
        "result": "pass",
    }
    assert err(seeded, FLUX.format(**hot)) == "cspt_flux_above_limit"
    hot["peak"] = "850"
    hot["aim"] = "25"
    assert err(seeded, FLUX.format(**hot)) == "cspt_aim_points_above_tower"
    hot["aim"] = "24"
    hot["mean"] = "900"
    assert err(seeded, FLUX.format(**hot)) == "cspt_mean_flux_above_peak"
    assert ok(seeded, "csptflux list --tower TWR-01")["count"] == 1
    assert ok(seeded, "csptstress list --tower TWR-01 --result pass")["count"] == 1
