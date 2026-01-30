"""Desalination tank and tank-move CLI error paths.

The happy paths (fill/draw on confirmation, overfill, underflow)
live in test_desal_ops; this suite pins the refusals around
them through the real entry point: unknown parents, duplicate
codes, non-positive quantities, bad dates, invalid choices and
illegal lifecycle transitions, each with its typed error code
and exit status (1 conflict/not-found, 2 validation).
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, des_active_plant, err_status, ok

TANK = "destank add TNK-01 --plant DES-01 --name ProductTank" " --kind product --capacity-m3 20000"
MOVE = (
    "destankmove add MOV-01 --tank TNK-01 --kind fill"
    " --quantity-m3 5000 --occurred-on 2026-02-01"
)


def _active_tank(run: Runner) -> None:
    des_active_plant(run)
    ok(run, TANK)
    ok(run, "destank status TNK-01 active")


def test_show_unknown_tank_and_move(seeded: Runner) -> None:
    assert err_status(seeded, "destank show NOPE-01") == (1, "storage_tank_not_found")
    assert err_status(seeded, "destankmove show NOPE-01") == (1, "tank_move_not_found")
    assert err_status(seeded, "destank status NOPE-01 active") == (
        1,
        "storage_tank_not_found",
    )
    assert err_status(seeded, "destankmove status NOPE-01 void --on 2026-02-01") == (
        1,
        "tank_move_not_found",
    )


def test_add_tank_unknown_plant_and_duplicate_code(seeded: Runner) -> None:
    assert err_status(seeded, TANK.replace("DES-01", "NOPE-01")) == (
        1,
        "desalination_plant_not_found",
    )
    _active_tank(seeded)
    assert err_status(seeded, TANK) == (1, "duplicate_code")
    # The duplicate attempt wrote nothing: one tank, still empty.
    listed = ok(seeded, "destank list --plant DES-01")
    assert [row["code"] for row in listed["des_tanks"]] == ["TNK-01"]
    assert listed["des_tanks"][0]["level_milli_m3"] == 0


@pytest.mark.parametrize(
    ("capacity", "code"),
    [("0", "non_positive_value"), ("-10", "non_positive_value"), ("abc", "not_a_number")],
)
def test_add_tank_bad_capacity(seeded: Runner, capacity: str, code: str) -> None:
    des_active_plant(seeded)
    status, error = err_status(seeded, TANK.replace("20000", capacity))
    assert (status, error) == (2, code)
    assert ok(seeded, "destank list")["des_tanks"] == []


def test_add_tank_bad_kind_is_a_usage_error(seeded: Runner) -> None:
    des_active_plant(seeded)
    with pytest.raises(SystemExit) as raised:
        seeded(*TANK.replace("product", "bogus").split())
    assert raised.value.code == 2
    assert ok(seeded, "destank list")["des_tanks"] == []


def test_add_move_unknown_tank(seeded: Runner) -> None:
    des_active_plant(seeded)
    assert err_status(seeded, MOVE.replace("TNK-01", "NOPE-01")) == (
        1,
        "storage_tank_not_found",
    )


@pytest.mark.parametrize(
    ("quantity", "code"),
    [("0", "non_positive_value"), ("-1", "non_positive_value"), ("1.5.2", "not_a_number")],
)
def test_add_move_bad_quantity(seeded: Runner, quantity: str, code: str) -> None:
    _active_tank(seeded)
    status, error = err_status(seeded, MOVE.replace("5000", quantity))
    assert (status, error) == (2, code)
    assert ok(seeded, "destankmove list")["des_tank_moves"] == []


@pytest.mark.parametrize("day", ["2026-13-01", "2026-02-30", "not-a-date", "2026/02/01"])
def test_add_move_bad_date(seeded: Runner, day: str) -> None:
    _active_tank(seeded)
    status, error = err_status(seeded, MOVE.replace("2026-02-01", day))
    assert status == 2
    assert error == "bad_date"
    assert ok(seeded, "destankmove list")["des_tank_moves"] == []


def test_move_lifecycle_refusals(seeded: Runner) -> None:
    _active_tank(seeded)
    ok(seeded, MOVE)
    # Voiding a draft move is the creator's own dated decision;
    # only confirming is segregated (pinned in test_desal_ops).
    ok(seeded, "destankmove status MOV-01 void --on 2026-02-02")
    # A void move cannot be confirmed or voided again.
    assert err_status(
        seeded,
        "destankmove status MOV-01 confirmed --on 2026-02-03",
        actor="qa.lead",
    ) == (1, "bad_transition")
    assert err_status(
        seeded, "destankmove status MOV-01 void --on 2026-02-03", actor="qa.lead"
    ) == (1, "already_in_status")
    tank = ok(seeded, "destank show TNK-01")["des_tank"]
    assert tank["level_milli_m3"] == 0


def test_confirmed_move_cannot_be_reconfirmed_or_voided(seeded: Runner) -> None:
    _active_tank(seeded)
    ok(seeded, MOVE)
    ok(seeded, "destankmove status MOV-01 confirmed --on 2026-02-01", actor="qa.lead")
    assert err_status(
        seeded,
        "destankmove status MOV-01 confirmed --on 2026-02-02",
        actor="qa.lead",
    ) == (1, "already_in_status")
    assert err_status(
        seeded, "destankmove status MOV-01 void --on 2026-02-02", actor="qa.lead"
    ) == (1, "bad_transition")
    assert ok(seeded, "destank show TNK-01")["des_tank"]["level_milli_m3"] == 5_000_000


def test_tank_lifecycle_refusals(seeded: Runner) -> None:
    _active_tank(seeded)
    # Already active: no self-transition.
    assert err_status(seeded, "destank status TNK-01 active") == (1, "already_in_status")
    ok(seeded, "destank status TNK-01 retired")
    # Retired is terminal for the tank and refuses new moves.
    assert err_status(seeded, "destank status TNK-01 active") == (1, "bad_transition")
    status, error = err_status(seeded, MOVE)
    assert status == 1
    assert error == "tank_retired"


def test_list_filters(seeded: Runner) -> None:
    _active_tank(seeded)
    ok(seeded, TANK.replace("TNK-01", "TNK-02").replace("product", "feed"))
    ok(seeded, MOVE)
    by_kind = ok(seeded, "destank list --kind feed")
    assert [row["code"] for row in by_kind["des_tanks"]] == ["TNK-02"]
    by_status = ok(seeded, "destank list --status active")
    assert [row["code"] for row in by_status["des_tanks"]] == ["TNK-01"]
    by_plant = ok(seeded, "destank list --plant DES-01")
    assert len(by_plant["des_tanks"]) == 2
    moves = ok(seeded, "destankmove list --tank TNK-01 --kind fill")
    assert [row["code"] for row in moves["des_tank_moves"]] == ["MOV-01"]
    assert ok(seeded, "destankmove list --kind draw")["des_tank_moves"] == []
    with pytest.raises(SystemExit) as raised:
        seeded("destank", "list", "--kind", "bogus")
    assert raised.value.code == 2
    with pytest.raises(SystemExit) as raised:
        seeded("destankmove", "list", "--status", "bogus")
    assert raised.value.code == 2
