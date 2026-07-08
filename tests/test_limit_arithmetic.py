"""Directional limit arithmetic shared by safety-check registers.

The DRI and gigafactory safety modules carried exact copies of
derive_result/margin_bp (the module-layout duplicate guard
flagged them); the derivation now lives in units and both
registers keep only their kind-direction declaration.
"""

from __future__ import annotations

import pytest

from solvara import dri_safety, giga_safety
from solvara.units import limit_margin_bp, limit_result


@pytest.mark.parametrize(
    ("minimum", "measured", "limit", "expected"),
    [
        (True, 110, 100, "pass"),
        (True, 100, 100, "pass"),
        (True, 99, 100, "fail"),
        (False, 90, 100, "pass"),
        (False, 100, 100, "pass"),
        (False, 101, 100, "fail"),
        (True, 0, 0, "pass"),
        (False, 0, 0, "pass"),
        (True, -5, -10, "pass"),
        (False, -5, -10, "fail"),
    ],
)
def test_limit_result_boundary_passes(
    minimum: bool, measured: int, limit: int, expected: str
) -> None:
    assert limit_result(minimum, measured, limit) == expected


@pytest.mark.parametrize(
    ("minimum", "measured", "limit", "expected"),
    [
        (True, 110, 100, 1000),
        (True, 90, 100, -1000),
        (True, 100, 100, 0),
        (False, 90, 100, 1000),
        (False, 110, 100, -1000),
        (False, 100, 100, 0),
        (True, 1, 3, -6667),
        (False, 1, 3, 6667),
        (True, 5, 0, None),
        (False, 5, 0, None),
    ],
)
def test_limit_margin_bp_signed_headroom(
    minimum: bool, measured: int, limit: int, expected: int | None
) -> None:
    assert limit_margin_bp(minimum, measured, limit) == expected


def test_dri_safety_kinds_keep_their_directions() -> None:
    assert dri_safety.derive_result("pressure_relief", 90, 100) == "fail"
    assert dri_safety.derive_result("h2_leak", 90, 100) == "pass"
    assert dri_safety.margin_bp("inert_purge", 110, 100) == 1000
    assert dri_safety.margin_bp("e_stop", 110, 100) == -1000


def test_giga_safety_kinds_keep_their_directions() -> None:
    assert giga_safety.derive_result("insulation", 90, 100) == "fail"
    assert giga_safety.derive_result("vent_gas", 90, 100) == "pass"
    assert giga_safety.margin_bp("clamp_force", 110, 100) == 1000
    assert giga_safety.margin_bp("thermal_runaway", 110, 100) == -1000
