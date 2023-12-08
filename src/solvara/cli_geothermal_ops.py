"""CLI for reinjection, workovers, output and heat sales."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import geo_ops, geo_output
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, money, or_empty, price = _cf.energy, _cf.money, _cf.or_empty, _cf.price
_PLANT_REQ = _F("--plant", kw="plant_code", **REQ)
_PLANT_FILTER = _F("--plant", kw="plant_code")

_REINJECT: Columns = [
    "code",
    "plant",
    "period_start",
    "period_end",
    "produced_kg",
    "reinjected_kg",
    "compliance_bp",
    "target_bp",
    "meets_target",
    "status",
    "confirmed_by",
]
_WORKOVER: Columns = [
    "code",
    "well",
    "plant",
    "kind",
    "scheduled_on",
    "status",
    ("cost_usd", "cost $"),
    "approved_by",
    "completed_by",
]
_OUTPUT: Columns = [
    "code",
    "plant",
    "period_start",
    "period_end",
    ("electric_kwh", "electric kWh"),
    ("heat_kwh", "heat kWh"),
    "capacity_factor_bp",
    "heat_unsold_wh",
    "status",
]
_SALE: Columns = [
    "code",
    "plant",
    "output",
    "buyer",
    ("heat_kwh", "heat kWh"),
    ("price_usd_per_kwh", "price $/kWh"),
    ("amount_usd", "amount $"),
    "status",
]


def _reinject_group(sub: SubParsers) -> None:
    unit = ("geo_reinjection_record", _REINJECT)
    command_group(
        sub,
        "georeinject",
        "reinjection compliance records",
        (
            _E(
                "add",
                "draft a reinjection period record",
                *unit,
                geo_ops.add_reinjection,
                (
                    _cf.CODE_FIELD,
                    _PLANT_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F("--produced-kg", type=int, **REQ),
                    _F("--reinjected-kg", type=int, **REQ),
                    _F("--vented-kg", type=int, default=0),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list reinjection records",
                "geo_reinjection_records",
                _REINJECT,
                geo_ops.list_reinjection,
                (
                    _PLANT_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=geo_ops.REINJECTION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one reinjection record",
                *unit,
                geo_ops.get_reinjection,
                (_cf.CODE_FIELD,),
            ),
            _cf.status_leaf(
                "status",
                "confirmed (second person; waiver for shortfall)/void",
                "geo_reinjection_record",
                geo_ops.set_reinjection_status,
                geo_ops.REINJECTION_STATUSES,
                (_cf.ON_FIELD, _F("--waiver-reason", conv=or_empty)),
            ),
        ),
    )


def _workover_group(sub: SubParsers) -> None:
    unit = ("geo_workover", _WORKOVER)
    command_group(
        sub,
        "geoworkover",
        "well workovers",
        (
            _E(
                "add",
                "plan a well workover",
                *unit,
                geo_ops.add_workover,
                (
                    _cf.CODE_FIELD,
                    _F("--well", kw="well_code", **REQ),
                    _F("--kind", choices=geo_ops.WORKOVER_KINDS, **REQ),
                    _F("--scheduled-on", **REQ),
                    _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list workovers",
                "geo_workovers",
                _WORKOVER,
                geo_ops.list_workovers,
                (
                    _F("--well", kw="well_code"),
                    _PLANT_FILTER,
                    _F("--status", choices=geo_ops.WORKOVER_STATUSES),
                    _F("--kind", choices=geo_ops.WORKOVER_KINDS),
                ),
            ),
            _R("show", "show one workover", *unit, geo_ops.get_workover, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "approved (second person)/in_progress/completed (third hand)/cancelled",
                "geo_workover",
                geo_ops.set_workover_status,
                geo_ops.WORKOVER_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def _output_group(sub: SubParsers) -> None:
    unit = ("geo_output_record", _OUTPUT)
    command_group(
        sub,
        "geooutput",
        "geothermal electric and heat output",
        (
            _E(
                "add",
                "draft an output period record",
                *unit,
                geo_output.add_output,
                (
                    _cf.CODE_FIELD,
                    _PLANT_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F("--electric-kwh", kw="electric_wh", conv=energy("electric_kwh"), **REQ),
                    _F("--heat-kwh", kw="heat_wh", conv=energy("heat_kwh"), **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list output records",
                "geo_output_records",
                _OUTPUT,
                geo_output.list_outputs,
                (
                    _PLANT_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=geo_output.OUTPUT_STATUSES),
                ),
            ),
            _R("show", "show one output record", *unit, geo_output.get_output, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "confirmed (second person)/void",
                "geo_output_record",
                geo_output.set_output_status,
                geo_output.OUTPUT_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def _sale_group(sub: SubParsers) -> None:
    unit = ("geo_heat_sale", _SALE)
    command_group(
        sub,
        "geoheatsale",
        "heat sales against confirmed output",
        (
            _E(
                "add",
                "draft a heat sale",
                *unit,
                geo_output.add_sale,
                (
                    _cf.CODE_FIELD,
                    _F("--output", kw="output_code", **REQ),
                    _F("--buyer", **REQ),
                    _F("--heat-kwh", kw="heat_wh", conv=energy("heat_kwh"), **REQ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=price("price"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list heat sales",
                "geo_heat_sales",
                _SALE,
                geo_output.list_sales,
                (
                    _PLANT_FILTER,
                    _F("--output", kw="output_code"),
                    _F("--status", choices=geo_output.SALE_STATUSES),
                    _F("--buyer"),
                ),
            ),
            _R("show", "show one heat sale", *unit, geo_output.get_sale, (_cf.CODE_FIELD,)),
            _cf.status_leaf(
                "status",
                "confirmed (second person)/settled (third hand)/void",
                "geo_heat_sale",
                geo_output.set_sale_status,
                geo_output.SALE_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _reinject_group(sub)
    _workover_group(sub)
    _output_group(sub)
    _sale_group(sub)
