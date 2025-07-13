"""Processing lots and element assays: mass decay and metal yields."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_brec_passports import collected_passport, received_transfer

LOT = (
    "breclot add {code} --passport {passport} --facility PlantA"
    " --process {process} --processed-on {processed}"
    " --input-kg {input_kg} --output-kg {output_kg}"
)
ASSAY = (
    "brecassay add {code} --lot {lot} --element {element}"
    " --theoretical-kg {theoretical} --recovered-kg {recovered}"
    " --purity-percent {purity} --method {method} --sampled-on {sampled}"
)


def add_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "passport": "BP-01",
        "process": "shred",
        "processed": "2026-01-20",
        "input_kg": "500",
        "output_kg": "420",
    }
    fields.update(over)
    return ok(run, LOT.format(**fields))["brec_lot"]


def verified_lot(
    run: Runner, code: str = "LOT-01", verify_on: str = "2026-01-21", **over: str
) -> None:
    add_lot(run, code=code, **over)
    ok(run, f"breclot status {code} verified --on {verify_on}", actor="qa.lead")


def add_assay(run: Runner, code: str = "AS-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "lot": "LOT-02",
        "element": "nickel",
        "theoretical": "60",
        "recovered": "54",
        "purity": "98",
        "method": "icp_ms",
        "sampled": "2026-01-27",
    }
    fields.update(over)
    return ok(run, ASSAY.format(**fields))["brec_assay"]


def processed_passport(run: Runner) -> None:
    collected_passport(run)
    received_transfer(run)
    ok(run, "brecpassport status BP-01 processing")
    verified_lot(run)
    verified_lot(
        run,
        code="LOT-02",
        verify_on="2026-01-26",
        process="hydromet",
        processed="2026-01-25",
        input_kg="420",
        output_kg="180",
    )


def test_lot_yield_and_stage_order(seeded: Runner) -> None:
    collected_passport(seeded)
    received_transfer(seeded)
    lot = add_lot(seeded)
    assert lot["yield_bp"] == 8400 and lot["loss_grams"] == 80_000
    assert lot["terminal"] is False and lot["input_share_bp"] == 10000
    # Input may not exceed the previous stage output.
    heavy = LOT.format(
        code="LOT-02",
        passport="BP-01",
        process="hydromet",
        processed="2026-01-25",
        input_kg="421",
        output_kg="180",
    )
    assert err(seeded, heavy) == "brec_input_above_previous_output"
    # Stages do not run backwards.
    backwards = LOT.format(
        code="LOT-02",
        passport="BP-01",
        process="dismantle",
        processed="2026-01-25",
        input_kg="420",
        output_kg="400",
    )
    assert err(seeded, backwards) == "brec_stage_out_of_order"
    # The recorder cannot verify their own lot.
    assert err(seeded, "breclot status LOT-01 verified --on 2026-01-21") != ""
    ok(seeded, "breclot status LOT-01 verified --on 2026-01-21", actor="qa.lead")
    terminal = add_lot(
        seeded,
        code="LOT-02",
        process="hydromet",
        processed="2026-01-25",
        input_kg="420",
        output_kg="180",
    )
    assert terminal["terminal"] is True
    extra = LOT.format(
        code="LOT-03",
        passport="BP-01",
        process="pyromet",
        processed="2026-01-26",
        input_kg="180",
        output_kg="100",
    )
    assert err(seeded, extra) == "brec_terminal_stage_done"
    listed = ok(seeded, "breclot list --passport BP-01 --process hydromet")
    assert [row["code"] for row in listed["brec_lots"]] == ["LOT-02"]


def test_lot_blocked_while_dispatched(seeded: Runner) -> None:
    collected_passport(seeded)
    from tests.test_brec_passports import add_transfer

    add_transfer(seeded)
    assert (
        err(
            seeded,
            LOT.format(
                code="LOT-01",
                passport="BP-01",
                process="shred",
                processed="2026-01-20",
                input_kg="500",
                output_kg="420",
            ),
        )
        == "brec_transfer_open"
    )
    over = LOT.format(
        code="LOT-01",
        passport="BP-01",
        process="shred",
        processed="2026-01-20",
        input_kg="500",
        output_kg="501",
    )
    assert err(seeded, over) == "brec_output_above_input"


def test_assay_recovery_and_chemistry_caps(seeded: Runner) -> None:
    processed_passport(seeded)
    assay = add_assay(seeded)
    assert assay["recovery_bp"] == 9000 and assay["unrecovered_grams"] == 6000
    assert assay["pure_recovered_grams"] == 52_920
    # One live assay per element per lot.
    assert (
        err(
            seeded,
            ASSAY.format(
                code="AS-02",
                lot="LOT-02",
                element="nickel",
                theoretical="60",
                recovered="54",
                purity="98",
                method="xrf",
                sampled="2026-01-27",
            ),
        )
        == "brec_assay_element_taken"
    )
    # Recovered metal cannot exceed the lot output or the theory.
    assert (
        err(
            seeded,
            ASSAY.format(
                code="AS-02",
                lot="LOT-02",
                element="cobalt",
                theoretical="200",
                recovered="190",
                purity="98",
                method="xrf",
                sampled="2026-01-27",
            ),
        )
        == "brec_recovered_above_output"
    )
    assert (
        err(
            seeded,
            ASSAY.format(
                code="AS-02",
                lot="LOT-02",
                element="cobalt",
                theoretical="20",
                recovered="21",
                purity="98",
                method="xrf",
                sampled="2026-01-27",
            ),
        )
        == "brec_recovered_above_theoretical"
    )
    # An NMC pack yields no lead.
    assert (
        err(
            seeded,
            ASSAY.format(
                code="AS-02",
                lot="LOT-02",
                element="lead",
                theoretical="20",
                recovered="10",
                purity="98",
                method="xrf",
                sampled="2026-01-27",
            ),
        )
        == "brec_element_not_in_chemistry"
    )
    listed = ok(seeded, "brecassay list --lot LOT-02 --element nickel")
    assert [row["code"] for row in listed["brec_assays"]] == ["AS-01"]


def test_close_needs_verified_assay_and_no_open_records(seeded: Runner) -> None:
    processed_passport(seeded)
    ok(seeded, "brecpassport status BP-01 recycled")
    assert err(seeded, "brecpassport status BP-01 closed") == "brec_no_verified_assay"
    add_assay(seeded)
    assert err(seeded, "brecpassport status BP-01 closed") == "brec_records_unverified"
    assert err(seeded, "brecassay status AS-01 verified --on 2026-01-28") != ""
    ok(seeded, "brecassay status AS-01 verified --on 2026-01-28", actor="qa.lead")
    closed = ok(seeded, "brecpassport status BP-01 closed")["brec_passport"]
    assert closed["status"] == "closed"
    # Closed passports take no further custody transfers.
    from tests.test_brec_passports import TRANSFER

    assert (
        err(
            seeded,
            TRANSFER.format(
                code="TR-09",
                passport="BP-01",
                sender="RecyclerCo",
                receiver="PlantA",
                shipped="2026-02-01",
                mass="100",
                doc="DOC-9",
            ),
        )
        == "brec_passport_closed"
    )
