"""Battery passports and custody transfers: serials and chains."""

from __future__ import annotations

from tests.conftest import Runner, err, ok

PASSPORT = (
    "brecpassport add {code} --site {site} --serial {serial}"
    " --chemistry {chemistry} --manufacturer Acme --model PackX"
    " --manufactured-on {manufactured} --nominal-kwh {nominal}"
    " --mass-kg {mass} --soh-percent {soh}{retired}"
)
TRANSFER = (
    "brectransfer add {code} --passport {passport}"
    " --from-party {sender} --to-party {receiver}"
    " --shipped-on {shipped} --mass-kg {mass} --document-ref {doc}"
)


def add_passport(run: Runner, code: str = "BP-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "site": "SITE-01",
        "serial": "SN-001",
        "chemistry": "nmc",
        "manufactured": "2020-01-15",
        "nominal": "100",
        "mass": "500",
        "soh": "72",
        "retired": " --retired-on 2026-01-10",
    }
    fields.update(over)
    return ok(run, PASSPORT.format(**fields))["brec_passport"]


def collected_passport(run: Runner, code: str = "BP-01", **over: str) -> None:
    add_passport(run, code=code, **over)
    ok(run, f"brecpassport status {code} retired")
    ok(run, f"brecpassport status {code} collected")


def add_transfer(run: Runner, code: str = "TR-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "passport": "BP-01",
        "sender": "SiteOps",
        "receiver": "RecyclerCo",
        "shipped": "2026-01-12",
        "mass": "500",
        "doc": "DOC-1",
    }
    fields.update(over)
    return ok(run, TRANSFER.format(**fields))["brec_transfer"]


def received_transfer(run: Runner, code: str = "TR-01", **over: str) -> None:
    add_transfer(run, code=code, **over)
    ok(run, f"brectransfer status {code} received --on 2026-01-14", actor="qa.lead")


def test_passport_derivations_and_serial_uniqueness(seeded: Runner) -> None:
    passport = add_passport(seeded)
    assert passport["status"] == "registered" and passport["site"] == "SITE-01"
    assert passport["residual_wh"] == 72_000
    assert passport["specific_energy_wh_per_kg_milli"] == 200_000
    assert passport["mass_grams"] == 500_000 and passport["soh_bp"] == 7200
    listed = ok(seeded, "brecpassport list --site SITE-01 --chemistry nmc")
    assert [row["code"] for row in listed["brec_passports"]] == ["BP-01"]
    assert err(seeded, "brecpassport show BP-99") == "brec_passport_not_found"
    duplicate = PASSPORT.format(
        code="BP-02",
        site="SITE-01",
        serial="SN-001",
        chemistry="lfp",
        manufactured="2021-01-01",
        nominal="50",
        mass="300",
        soh="80",
        retired="",
    )
    assert err(seeded, duplicate) == "brec_serial_taken"
    early = PASSPORT.format(
        code="BP-03",
        site="SITE-01",
        serial="SN-003",
        chemistry="lfp",
        manufactured="2026-02-01",
        nominal="50",
        mass="300",
        soh="80",
        retired=" --retired-on 2026-01-01",
    )
    assert err(seeded, early) == "brec_retired_before_manufacture"


def test_passport_lifecycle_needs_retirement_date(seeded: Runner) -> None:
    add_passport(seeded, retired="")
    assert err(seeded, "brecpassport status BP-01 retired") == "brec_passport_not_retired"
    ok(seeded, "brecpassport status BP-01 quarantined")
    # Release from quarantine still needs the retirement date.
    assert err(seeded, "brecpassport status BP-01 retired") == "brec_passport_not_retired"
    add_passport(seeded, code="BP-02", serial="SN-002")
    ok(seeded, "brecpassport status BP-02 retired")
    assert err(seeded, "brecpassport status BP-02 processing") != ""
    ok(seeded, "brecpassport status BP-02 collected")
    ok(seeded, "brecpassport status BP-02 processing")
    # No verified lot yet, so recycled is refused.
    assert err(seeded, "brecpassport status BP-02 recycled") == "brec_no_verified_lot"


def test_transfer_chain_continuity_and_second_person(seeded: Runner) -> None:
    collected_passport(seeded)
    transfer = add_transfer(seeded)
    assert transfer["status"] == "dispatched" and transfer["in_transit"] is True
    assert transfer["mass_share_bp"] == 10000
    # Only one dispatched transfer at a time.
    second = TRANSFER.format(
        code="TR-02",
        passport="BP-01",
        sender="RecyclerCo",
        receiver="PlantA",
        shipped="2026-01-13",
        mass="500",
        doc="DOC-2",
    )
    assert err(seeded, second) == "brec_transfer_already_open"
    # The dispatcher cannot certify arrival; receipt predates nothing.
    assert err(seeded, "brectransfer status TR-01 received --on 2026-01-14") != ""
    assert (
        err(seeded, "brectransfer status TR-01 received --on 2026-01-11", actor="qa.lead")
        == "brec_received_before_shipment"
    )
    received = ok(seeded, "brectransfer status TR-01 received --on 2026-01-14", actor="qa.lead")[
        "brec_transfer"
    ]
    assert received["received_by"] == "qa.lead" and received["in_transit"] is False
    # The next sender must be the party that received the battery.
    broken = TRANSFER.format(
        code="TR-03",
        passport="BP-01",
        sender="SiteOps",
        receiver="PlantA",
        shipped="2026-01-15",
        mass="500",
        doc="DOC-3",
    )
    assert err(seeded, broken) == "brec_chain_break"
    add_transfer(seeded, code="TR-04", sender="RecyclerCo", receiver="PlantA", shipped="2026-01-15")
    listed = ok(seeded, "brectransfer list --passport BP-01 --status dispatched")
    assert [row["code"] for row in listed["brec_transfers"]] == ["TR-04"]


def test_transfer_mass_and_timing_caps(seeded: Runner) -> None:
    add_passport(seeded)
    # Registered passports do not move.
    assert (
        err(
            seeded,
            TRANSFER.format(
                code="TR-01",
                passport="BP-01",
                sender="SiteOps",
                receiver="RecyclerCo",
                shipped="2026-01-12",
                mass="500",
                doc="DOC-1",
            ),
        )
        == "brec_passport_not_movable"
    )
    ok(seeded, "brecpassport status BP-01 retired")
    heavy = TRANSFER.format(
        code="TR-01",
        passport="BP-01",
        sender="SiteOps",
        receiver="RecyclerCo",
        shipped="2026-01-12",
        mass="501",
        doc="DOC-1",
    )
    assert err(seeded, heavy) == "brec_transfer_mass_above_passport"
    early = TRANSFER.format(
        code="TR-01",
        passport="BP-01",
        sender="SiteOps",
        receiver="RecyclerCo",
        shipped="2026-01-09",
        mass="500",
        doc="DOC-1",
    )
    assert err(seeded, early) == "brec_shipped_before_retirement"
    same = TRANSFER.format(
        code="TR-01",
        passport="BP-01",
        sender="SiteOps",
        receiver="SiteOps",
        shipped="2026-01-12",
        mass="500",
        doc="DOC-1",
    )
    assert err(seeded, same) == "brec_transfer_same_party"
