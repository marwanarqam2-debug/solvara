"""CLI for tidal lagoon operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import tlag_cycles, tlag_lagoons, tlag_reports, tlag_sluices, tlag_turbines
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_LAGOON_REQ, _LAGOON_FILTER = _cf.ref_fields("lagoon")

_report_lines = _cf.report_lines(
    "{lagoon_count} tidal lagoons ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, turbine "
    "capacity {turbine_capacity_w} W, closed-cycle actual "
    "{actual_wh_total} Wh",
    (
        "lagoons",
        [
            "lagoon",
            "site",
            "status",
            "commissioned_turbines",
            "exchange_seconds",
            "recent_cycles",
            "realisation_bp",
            "concern",
        ],
    ),
)


def _milli(flag: str, kw: str, label: str) -> _cf.FieldSpec:
    return _F(flag, kw=kw, conv=_cf.milli(label), **REQ)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "tlaglagoon",
        "tidal lagoon",
        "tlag_lagoon",
        ["code", "site", "status", "turbine_capacity_w", "exchange_seconds"],
        add=(
            tlag_lagoons.add_lagoon,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _milli("--basin-area-km2", "basin_area_milli_km2", "basin_area"),
                _milli("--wall-length-m", "wall_length_milli_m", "wall_length"),
                _milli("--mean-range-m", "mean_range_milli_m", "mean_range"),
                _milli("--min-level-m", "min_level_milli_m", "min_level"),
                _milli("--max-level-m", "max_level_milli_m", "max_level"),
                _F(
                    "--grid-export-cap-kw",
                    kw="grid_export_cap_w",
                    conv=_cf.power("grid_export_cap"),
                    **REQ,
                ),
                _F(
                    "--design-annual-kwh",
                    kw="design_annual_wh",
                    conv=_cf.energy("design_annual"),
                    **REQ,
                ),
                _F("--target-operating-on", **REQ),
                _F("--consent-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=tlag_lagoons.LAGOON_STATUSES),
        ),
        get_one=tlag_lagoons.get_lagoon,
        list_fn=tlag_lagoons.list_lagoons,
        status=(tlag_lagoons.set_lagoon_status, tlag_lagoons.LAGOON_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "consent, exchange and generation concerns",
                "tlag_lagoon_report",
                tlag_reports.lagoon_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_tlag_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "tlagturbine",
        "lagoon turbine",
        "tlag_turbine",
        ["code", "lagoon", "kind", "status", "rated_kw", "rated_head_m"],
        add=(
            tlag_turbines.add_turbine,
            (
                _F("code"),
                _LAGOON_REQ,
                _F("--kind", choices=tlag_turbines.TURBINE_KINDS, **REQ),
                _F("--rated-kw", kw="rated_w", conv=_cf.power("rated"), **REQ),
                _milli("--runner-m", "runner_milli_m", "runner"),
                _milli("--min-head-m", "min_head_milli_m", "min_head"),
                _milli("--rated-head-m", "rated_head_milli_m", "rated_head"),
                _milli("--max-head-m", "max_head_milli_m", "max_head"),
                _NOTE,
            ),
        ),
        list_filters=(
            _LAGOON_FILTER,
            _F("--kind", choices=tlag_turbines.TURBINE_KINDS),
            _F("--status", choices=tlag_turbines.TURBINE_STATUSES),
        ),
        get_one=tlag_turbines.get_turbine,
        list_fn=tlag_turbines.list_turbines,
        status=(tlag_turbines.set_turbine_status, tlag_turbines.TURBINE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "tlagsluice",
        "lagoon sluice",
        "tlag_sluice",
        ["code", "lagoon", "kind", "status", "discharge_m3s"],
        add=(
            tlag_sluices.add_sluice,
            (
                _F("code"),
                _LAGOON_REQ,
                _F("--kind", choices=tlag_sluices.SLUICE_KINDS, **REQ),
                _milli("--width-m", "width_milli_m", "width"),
                _milli("--sill-level-m", "sill_level_milli_m", "sill_level"),
                _milli("--discharge-m3s", "discharge_milli_m3s", "discharge"),
                _NOTE,
            ),
        ),
        list_filters=(
            _LAGOON_FILTER,
            _F("--kind", choices=tlag_sluices.SLUICE_KINDS),
            _F("--status", choices=tlag_sluices.SLUICE_STATUSES),
        ),
        get_one=tlag_sluices.get_sluice,
        list_fn=tlag_sluices.list_sluices,
        status=(tlag_sluices.set_sluice_status, tlag_sluices.SLUICE_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "tlagcycle",
        "lagoon generation cycle",
        "tlag_cycle",
        ["code", "lagoon", "mode", "status", "starts_at", "predicted_kwh"],
        add=(
            tlag_cycles.add_cycle,
            (
                _F("code"),
                _LAGOON_REQ,
                _F("--mode", choices=tlag_cycles.CYCLE_MODES, **REQ),
                _F("--starts-at", **REQ),
                _F("--ends-at", **REQ),
                _milli("--start-level-m", "start_level_milli_m", "start_level"),
                _milli("--end-level-m", "end_level_milli_m", "end_level"),
                _F(
                    "--predicted-kwh",
                    kw="predicted_wh",
                    conv=_cf.energy("predicted"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LAGOON_FILTER,
            _F("--mode", choices=tlag_cycles.CYCLE_MODES),
            _F("--status", choices=tlag_cycles.CYCLE_STATUSES),
        ),
        get_one=tlag_cycles.get_cycle,
        list_fn=tlag_cycles.list_cycles,
        status=(
            tlag_cycles.set_cycle_status,
            tlag_cycles.CYCLE_STATUSES,
            (
                _ON,
                _F(
                    "--actual-kwh",
                    kw="actual_wh",
                    conv=_cf.opt(_cf.energy("actual"), None),
                ),
            ),
        ),
    )
