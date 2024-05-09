"""CLI for heat meters, readings, regimes and daily records.

Split from ``cli_district_heat`` (networks, substations, sources,
storage) at the operations seam.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import dh_meters, dh_ops, dh_reports
from solvara import district_heat as dh
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_district_heat import (
    _CODE_ONLY,
    _NETWORK_FILTER,
    _NETWORK_REQ,
    _NOTE,
    _ON,
    _SUBSTATION_FILTER,
    _SUBSTATION_REQ,
)

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt = _cf.energy, _cf.milli, _cf.opt
power, tenths = _cf.power, _cf.tenths
lines_report_command = _cf.lines_report_command

_METER: Columns = [
    "code",
    "substation",
    "network",
    "serial",
    "kind",
    "status",
    "reading_count",
    "unverified_count",
    "last_read_on",
]
_READING: Columns = [
    "code",
    "meter",
    "substation",
    "read_on",
    ("cumulative_kwh", "kWh"),
    ("delta_kwh", "delta kWh"),
    "value_cents",
    "status",
]
_REGIME: Columns = [
    "code",
    "network",
    "season",
    "supply_c",
    "return_c",
    "effective_from",
    "effective_to",
    "status",
]
_DAILY: Columns = [
    "code",
    "network",
    "period_on",
    ("supplied_kwh", "supplied kWh"),
    ("delivered_kwh", "delivered kWh"),
    "loss_bp",
    "loss_above_target",
    "status",
]
_METER_REQ = _F("--meter", kw="meter_code", **REQ)
_METER_FILTER = _F("--meter", kw="meter_code")

_loss_lines = _cf.report_lines(
    "{record_count} confirmed days: supplied {supplied_kwh} kWh, loss "
    "{loss_kwh} kWh ({loss_bp} bp), {days_above_target} days above target",
    (
        "by_network",
        ["network", "days", "loss_bp", "loss_target_bp", "days_above_target", "above_target"],
    ),
)
_metering_lines = _cf.report_lines(
    "{meter_count} heat meters, {faulty_count} faulty; verified delivered "
    "{verified_delivered_kwh} kWh worth {verified_value_cents} cents, "
    "{unverified_count} unverified readings",
    ("by_network", ["network", "meters", "faulty", "unverified_readings"]),
)


def _meter_group(sub: SubParsers) -> None:
    unit = ("dh_heat_meter", _METER)
    command_group(
        sub,
        "dhmeter",
        "customer heat meter register",
        (
            _E(
                "add",
                "register a heat meter at a substation",
                *unit,
                dh_meters.add_meter,
                (
                    _F("code"),
                    _SUBSTATION_REQ,
                    _F("--serial", **REQ),
                    _F("--kind", choices=dh_meters.METER_KINDS, **REQ),
                    _F("--multiplier", type=int, **REQ),
                    _F("--installed-on", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list heat meters with reading position",
                "dh_heat_meters",
                _METER,
                dh_meters.list_meters,
                (
                    _SUBSTATION_FILTER,
                    _NETWORK_FILTER,
                    _F("--status", choices=dh_meters.METER_STATUSES),
                    _F("--kind", choices=dh_meters.METER_KINDS),
                ),
            ),
            _R("show", "show one heat meter", *unit, dh_meters.get_meter, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "active/faulty/retired",
                "dh_heat_meter",
                dh_meters.set_meter_status,
                dh_meters.METER_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "meter health and verified delivered heat",
                "dh_metering_report",
                dh_reports.metering_report,
                (_NETWORK_FILTER,),
                _metering_lines,
                negative="has_metering_concern",
            ),
        ),
    )


def _reading_group(sub: SubParsers) -> None:
    unit = ("dh_meter_reading", _READING)
    command_group(
        sub,
        "dhreading",
        "customer heat meter readings",
        (
            _E(
                "add",
                "record a cumulative heat meter reading",
                *unit,
                dh_meters.add_reading,
                (
                    _F("code"),
                    _METER_REQ,
                    _F("--read-on", **REQ),
                    _F(
                        "--cumulative-kwh",
                        kw="cumulative_wh",
                        conv=energy("cumulative"),
                        **REQ,
                    ),
                    _F("--supply-c", kw="supply_tenths_c", conv=tenths("supply"), **REQ),
                    _F("--return-c", kw="return_tenths_c", conv=tenths("return"), **REQ),
                    _F("--flow-m3", kw="flow_milli_m3", conv=milli("flow"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list readings with derived delta and value",
                "dh_meter_readings",
                _READING,
                dh_meters.list_readings,
                (
                    _METER_FILTER,
                    _SUBSTATION_FILTER,
                    _NETWORK_FILTER,
                    _F("--status", choices=dh_meters.READING_STATUSES),
                ),
            ),
            _R("show", "show one reading", *unit, dh_meters.get_reading, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "dh_meter_reading",
                dh_meters.set_reading_status,
                dh_meters.READING_STATUSES,
                (_ON,),
            ),
        ),
    )


def _regime_group(sub: SubParsers) -> None:
    unit = ("dh_regime", _REGIME)
    command_group(
        sub,
        "dhregime",
        "supply/return temperature regimes",
        (
            _E(
                "add",
                "draft a seasonal temperature regime",
                *unit,
                dh_ops.add_regime,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--name", **REQ),
                    _F("--season", choices=dh.SEASONS, **REQ),
                    _F("--supply-c", kw="supply_tenths_c", conv=tenths("supply"), **REQ),
                    _F("--return-c", kw="return_tenths_c", conv=tenths("return"), **REQ),
                    _F("--effective-from", **REQ),
                    _F("--effective-to", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list temperature regimes",
                "dh_regimes",
                _REGIME,
                dh_ops.list_regimes,
                (
                    _NETWORK_FILTER,
                    _F("--status", choices=dh_ops.REGIME_STATUSES),
                    _F("--season", choices=dh.SEASONS),
                ),
            ),
            _R("show", "show one regime", *unit, dh_ops.get_regime, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/retired",
                "dh_regime",
                dh_ops.set_regime_status,
                dh_ops.REGIME_STATUSES,
            ),
        ),
    )


def _daily_group(sub: SubParsers) -> None:
    unit = ("dh_daily_record", _DAILY)
    command_group(
        sub,
        "dhdaily",
        "daily supplied/delivered heat and network losses",
        (
            _E(
                "add",
                "record one day of supplied and delivered heat",
                *unit,
                dh_ops.add_daily,
                (
                    _F("code"),
                    _NETWORK_REQ,
                    _F("--period-on", **REQ),
                    _F("--supplied-kwh", kw="supplied_wh", conv=energy("supplied"), **REQ),
                    _F("--delivered-kwh", kw="delivered_wh", conv=energy("delivered"), **REQ),
                    _F("--peak-kw", kw="peak_w", conv=power("peak"), **REQ),
                    _F(
                        "--avg-supply-c",
                        kw="avg_supply_tenths_c",
                        conv=tenths("avg_supply"),
                        **REQ,
                    ),
                    _F(
                        "--avg-return-c",
                        kw="avg_return_tenths_c",
                        conv=tenths("avg_return"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list daily records with derived losses",
                "dh_daily_records",
                _DAILY,
                dh_ops.list_daily,
                (_NETWORK_FILTER, _F("--status", choices=dh_ops.DAILY_STATUSES)),
            ),
            _R("show", "show one daily record", *unit, dh_ops.get_daily, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/confirmed (second person)/locked",
                "dh_daily_record",
                dh_ops.set_daily_status,
                dh_ops.DAILY_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "confirmed network losses against target",
                "dh_loss_report",
                dh_reports.loss_report,
                (
                    _NETWORK_FILTER,
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _loss_lines,
                negative="has_loss_concern",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _meter_group(sub)
    _reading_group(sub)
    _regime_group(sub)
    _daily_group(sub)
    from solvara import cli_dh_plans

    cli_dh_plans.register(sub)
