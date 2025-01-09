"""Waste manifests, assurance bonds and restoration surveys."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok
from tests.test_decom_programs import BOND, active_program, add_program, add_task

MANIFEST = (
    "decomwaste add {code} --program PRG-01 --material {material}"
    " --destination RecyclerCo --carrier HaulCo --mass-kg {mass}"
)
SURVEY = (
    "decomsurvey add {code} --program PRG-01 --kind {kind}"
    " --surveyed-on 2027-11-01 --score-percent {score}"
    " --threshold-percent {threshold}"
)


def test_waste_manifest_lifecycle(seeded: Runner) -> None:
    add_program(seeded)
    manifest = ok(seeded, MANIFEST.format(code="WST-01", material="pv_module", mass="12000"))
    assert manifest["decom_waste_manifest"]["mass_grams"] == 12_000_000
    assert manifest["decom_waste_manifest"]["recycling_bp"] == 0
    # Shipping is physical work: draft program refuses.
    assert err(seeded, "decomwaste status WST-01 shipped --on 2027-03-01") == (
        "decom_program_not_active"
    )
    add_task(seeded)
    ok(seeded, BOND.format(code="BND-01", program="PRG-01", amount="120000", expires="2028-06-30"))
    ok(seeded, "decombond status BND-01 active")
    ok(seeded, "decomprog status PRG-01 active")
    assert (
        err(seeded, "decomwaste status WST-01 shipped --on 2027-03-01 --recycled-kg 10")
        == "decom_recycled_early"
    )
    ok(seeded, "decomwaste status WST-01 shipped --on 2027-03-01")
    # In-transit waste blocks program cancellation.
    assert err(seeded, "decomprog status PRG-01 cancelled") == "decom_waste_open"
    assert err(seeded, "decomwaste status WST-01 received --on 2027-03-05") == (
        "decom_recycled_required"
    )
    assert (
        err(seeded, "decomwaste status WST-01 received --on 2027-02-01 --recycled-kg 10")
        == "decom_received_before_shipped"
    )
    assert (
        err(seeded, "decomwaste status WST-01 received --on 2027-03-05 --recycled-kg 12001")
        == "decom_recycled_above_mass"
    )
    received = ok(seeded, "decomwaste status WST-01 received --on 2027-03-05 --recycled-kg 10800")[
        "decom_waste_manifest"
    ]
    assert received["recycling_bp"] == 9000
    ok(seeded, "decomwaste status WST-01 closed")
    program = ok(seeded, "decomprog show PRG-01")["decom_program"]
    assert program["waste_grams"] == 12_000_000 and program["recycling_bp"] == 9000
    listed = ok(seeded, "decomwaste list --program PRG-01 --material pv_module")
    assert [row["code"] for row in listed["decom_waste_manifests"]] == ["WST-01"]


def test_waste_rejection_and_redispatch(seeded: Runner) -> None:
    active_program(seeded)
    ok(seeded, MANIFEST.format(code="WST-01", material="battery", mass="500"))
    ok(seeded, "decomwaste status WST-01 shipped --on 2027-03-01")
    ok(seeded, "decomwaste status WST-01 rejected")
    # A rejected load is unsettled: it cannot be received directly.
    assert (
        err(seeded, "decomwaste status WST-01 received --on 2027-03-02 --recycled-kg 1")
        == "bad_transition"
    )
    ok(seeded, "decomwaste status WST-01 shipped --on 2027-03-10")
    received = ok(seeded, "decomwaste status WST-01 received --on 2027-03-12 --recycled-kg 450")[
        "decom_waste_manifest"
    ]
    assert received["shipped_on"] == "2027-03-10" and received["recycling_bp"] == 9000
    assert err_status(seeded, MANIFEST.format(code="WST-02", material="steel", mass="0"))[0] == 2
    assert err(seeded, MANIFEST.format(code="WST-01", material="steel", mass="1")) == (
        "duplicate_code"
    )


def test_bond_lifecycle(seeded: Runner) -> None:
    add_program(seeded)
    bad = BOND.format(code="BND-01", program="PRG-01", amount="1000", expires="2026-12-01")
    assert err_status(seeded, bad) == (2, "decom_bond_window_invalid")
    bond = ok(
        seeded,
        BOND.format(code="BND-01", program="PRG-01", amount="120000", expires="2028-06-30"),
    )["decom_bond"]
    assert bond["status"] == "draft" and bond["amount_cents"] == 12_000_000
    assert err(seeded, "decombond status BND-01 released") == "bad_transition"
    ok(seeded, "decombond status BND-01 active")
    # Cannot expire on paper before the expiry date.
    assert err(seeded, "decombond status BND-01 expired") == "not_ended"
    assert err(seeded, "decombond status BND-01 released") == "decom_bond_release_early"
    called = ok(seeded, "decombond status BND-01 called")["decom_bond"]
    assert called["status"] == "called"
    assert err(seeded, "decombond status BND-01 active") == "bad_transition"
    listed = ok(seeded, "decombond list --program PRG-01 --status called")["decom_bonds"]
    assert [row["code"] for row in listed] == ["BND-01"]
    status, payload, _ = seeded("decombond", "show", "NOPE-01")
    assert (status, payload["error"]) == (1, "decom_bond_not_found")  # type: ignore[index]


def test_survey_derived_result_and_second_person(seeded: Runner) -> None:
    active_program(seeded)
    passing = ok(seeded, SURVEY.format(code="SUR-01", kind="soil", score="92.5", threshold="85"))[
        "decom_survey"
    ]
    assert passing["score_bp"] == 9250 and passing["passed"] is True
    assert passing["result"] == "pass" and passing["score_percent"] == "92.50%"
    failing = ok(seeded, SURVEY.format(code="SUR-02", kind="water", score="70", threshold="85"))[
        "decom_survey"
    ]
    assert failing["passed"] is False and failing["result"] == "fail"
    assert err(seeded, "decomsurvey status SUR-01 verified --on 2027-11-05") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "decomsurvey status SUR-01 verified --on 2027-10-01", actor="ecologist")
        == "decom_verified_before_survey"
    )
    verified = ok(seeded, "decomsurvey status SUR-01 verified --on 2027-11-05", actor="ecologist")[
        "decom_survey"
    ]
    assert verified["verified_by"] == "ecologist"
    ok(seeded, "decomsurvey status SUR-02 void")
    assert err(seeded, "decomsurvey status SUR-02 verified", actor="ecologist") == (
        "bad_transition"
    )
    assert (
        err_status(seeded, SURVEY.format(code="SUR-03", kind="soil", score="101", threshold="85"))[
            0
        ]
        == 2
    )
    assert err_status(
        seeded, SURVEY.format(code="SUR-03", kind="soil", score="90", threshold="0")
    ) == (2, "bad_threshold")
    listed = ok(seeded, "decomsurvey list --program PRG-01 --status verified")["decom_surveys"]
    assert [row["code"] for row in listed] == ["SUR-01"]
    program = ok(seeded, "decomprog show PRG-01")["decom_program"]
    assert program["surveys_passed"] == 1
