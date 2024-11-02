"""Shared CLI field specs and report lines for desalination.

Split from cli_desal.py so the register halves in cli_desal and
cli_desal_ops share one definition of every flag and report line.
"""

from __future__ import annotations

from typing import Any

from solvara import cli_fields as _cf
from solvara import desal_plants as plants

_F = _cf.field
REQ = _cf.REQ
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_TRAIN_REQ, _TRAIN_FILTER = _cf.ref_fields("train")
_MEMBRANE_REQ, _MEMBRANE_FILTER = _cf.ref_fields("membrane")
_OUTFALL_REQ, _OUTFALL_FILTER = _cf.ref_fields("outfall")
_TANK_REQ, _TANK_FILTER = _cf.ref_fields("tank")
_OFFTAKE_REQ, _OFFTAKE_FILTER = _cf.ref_fields("offtake")
_LINK_FILTER = _cf.ref_fields("energy-link")[1]
GEAR = plants.GEAR_STATUSES


def _r(flag: str, **kwargs: Any) -> _cf.FieldSpec:
    return _F(flag, **{**REQ, **kwargs})


def _c(flag: str, choices: tuple[str, ...]) -> _cf.FieldSpec:
    return _F(flag, choices=choices, **REQ)


def _f(flag: str, choices: tuple[str, ...]) -> _cf.FieldSpec:
    return _F(flag, choices=choices)


def _m(flag: str, kw: str, label: str) -> _cf.FieldSpec:
    return _F(flag, kw=kw, conv=_cf.milli(label), **REQ)


_plant_lines = _cf.report_lines(
    "{plant_count} plants as of {as_of}: {active_count} active, "
    "{design_capacity_m3_day} m3/day design, {quality_failures} "
    "quality failures",
    ("plants", ["plant", "site", "status", "train_cover_bp", "quality_failures"]),
)
_prod_lines = _cf.report_lines(
    "{confirmed_count} confirmed days: permeate {permeate_milli_m3} "
    "milli-m3, recovery {recovery_bp} bp, SEC {sec_milli_kwh_m3} "
    "milli-kWh/m3, renewable {renewable_share_bp} bp, "
    "{draft_count} drafts",
    (
        "plants",
        [
            "plant",
            "days",
            "permeate_milli_m3",
            "recovery_bp",
            "sec_milli_kwh_m3",
            "renewable_share_bp",
        ],
    ),
)
_offtake_lines = _cf.report_lines(
    "{offtake_count} offtakes as of {as_of}: {active_count} active, "
    "delivered {delivered_milli_m3} milli-m3 worth "
    "{delivered_value_cents} cents",
    ("offtakes", ["offtake", "plant", "buyer", "status", "delivered_bp"]),
)
