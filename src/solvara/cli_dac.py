"""CLI for direct air capture sorbent plant operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    dac_ageing,
    dac_contactors,
    dac_purity,
    dac_regenerations,
    dac_reports,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CONTACTOR_REQ, _CONTACTOR_FILTER = _cf.ref_fields("contactor")
_REGEN_FILTER = _cf.ref_fields("regeneration")[1]

_report_lines = _cf.report_lines(
    "{contactor_count} DAC contactors ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{regeneration_count} regeneration cycles, "
    "{verified_co2_kg} verified kg CO2 released, "
    "{failed_regeneration_count} failed cycles, "
    "{failed_purity_count} failed purity assays, "
    "{unverified_count} unverified records",
    (
        "contactors",
        [
            "contactor",
            "site",
            "sorbent_kind",
            "regen_mode",
            "status",
            "regenerations",
            "mean_recovery_bp",
            "latest_purity_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "daccontactor",
        "DAC contactor",
        "dac_contactor",
        ["code", "site", "sorbent_kind", "regen_mode", "status", "regenerations"],
        add=(
            dac_contactors.add_contactor,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--train-ref", **REQ),
                _F("--contactor-ref", **REQ),
                _F("--sorbent-kind", choices=dac_contactors.SORBENT_KINDS, **REQ),
                _F("--regen-mode", choices=dac_contactors.REGEN_MODES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--sorbent-mass-kg", conv=int, **REQ),
                _F("--frontal-area-milli-m2", conv=int, **REQ),
                _F("--air-flow-milli-m3-s", conv=int, **REQ),
                _F("--nominal-co2-kg-day", conv=int, **REQ),
                _F("--max-regen-temp-milli-c", conv=int, **REQ),
                _F("--min-purity-bp", conv=int, **REQ),
                _F("--design-cycles", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--sorbent-kind", choices=dac_contactors.SORBENT_KINDS),
            _F("--regen-mode", choices=dac_contactors.REGEN_MODES),
            _F("--status", choices=dac_contactors.CONTACTOR_STATUSES),
            _F("--train-ref"),
        ),
        get_one=dac_contactors.get_contactor,
        list_fn=dac_contactors.list_contactors,
        status=(
            dac_contactors.set_contactor_status,
            dac_contactors.CONTACTOR_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "capture cycle purity and sorbent ageing concerns",
                "dac_contactor_report",
                dac_reports.contactor_report,
                (
                    _F("--sorbent-kind", choices=dac_contactors.SORBENT_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_dac_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "dacregen",
        "regeneration cycle",
        "dac_regeneration",
        ["code", "contactor", "mode", "recovery_bp", "result", "status"],
        add=(
            dac_regenerations.add_regeneration,
            (
                _F("code"),
                _CONTACTOR_REQ,
                _F("--cycle-ref", **REQ),
                _F("--regenerated-on", **REQ),
                _F("--mode", choices=dac_contactors.REGEN_MODES, **REQ),
                _F("--duration-minutes", conv=int, **REQ),
                _F("--peak-temp-milli-c", conv=int, **REQ),
                _F("--pressure-milli-bar", conv=int, **REQ),
                _F("--steam-kg-milli", conv=int, **REQ),
                _F("--energy-kwh-milli", conv=int, **REQ),
                _F("--adsorbed-co2-kg-milli", conv=int, **REQ),
                _F("--released-co2-kg-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTACTOR_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--mode", choices=dac_contactors.REGEN_MODES),
            _F("--result", choices=dac_regenerations.RESULTS),
            _F("--status", choices=dac_regenerations.REGEN_STATUSES),
        ),
        get_one=dac_regenerations.get_regeneration,
        list_fn=dac_regenerations.list_regenerations,
        status=(
            dac_regenerations.set_regeneration_status,
            dac_regenerations.REGEN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "dacpurity",
        "purity assay",
        "dac_purity_assay",
        ["code", "contactor", "co2_bp", "grade", "result", "status"],
        add=(
            dac_purity.add_purity,
            (
                _F("code"),
                _CONTACTOR_REQ,
                _REGEN_FILTER,
                _F("--sampled-on", **REQ),
                _F("--co2-bp", conv=int, **REQ),
                _F("--oxygen-bp", conv=int, **REQ),
                _F("--nitrogen-bp", conv=int, **REQ),
                _F("--moisture-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTACTOR_FILTER,
            _REGEN_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=dac_purity.GRADES),
            _F("--result", choices=dac_purity.RESULTS),
            _F("--status", choices=dac_purity.PURITY_STATUSES),
        ),
        get_one=dac_purity.get_purity,
        list_fn=dac_purity.list_purity,
        status=(
            dac_purity.set_purity_status,
            dac_purity.PURITY_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "dacageing",
        "ageing assay",
        "dac_ageing_assay",
        ["code", "contactor", "retention_bp", "health", "status"],
        add=(
            dac_ageing.add_ageing,
            (
                _F("code"),
                _CONTACTOR_REQ,
                _F("--sampled-on", **REQ),
                _F("--cycles-completed", conv=int, **REQ),
                _F("--fresh-capacity-milli-mmol-g", conv=int, **REQ),
                _F("--capacity-milli-mmol-g", conv=int, **REQ),
                _F("--attrition-bp", conv=int, **REQ),
                _F("--oxidation-bp", conv=int, **REQ),
                _F("--pressure-drop-milli-bar", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTACTOR_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=dac_ageing.HEALTHS),
            _F("--status", choices=dac_ageing.AGEING_STATUSES),
        ),
        get_one=dac_ageing.get_ageing,
        list_fn=dac_ageing.list_ageing,
        status=(
            dac_ageing.set_ageing_status,
            dac_ageing.AGEING_STATUSES,
            (_ON,),
        ),
    )
